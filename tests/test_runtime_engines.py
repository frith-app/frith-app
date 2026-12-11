import configparser
import importlib.util
import os
import subprocess
import tempfile
import types
import unittest

try:
    from shiel.runtime.engines import (
        ExternalEndpointWorker,
        LlamaRouterWorker,
        StandaloneProcessWorker,
        WorkerFactory,
        build_llama_preset_ini,
        create_worker_for_spec,
        default_cache_ram_mib,
        pick_free_port,
    )
except ModuleNotFoundError as exc:
    if exc.name != "shiel.runtime.registry":
        raise
    import shiel  # noqa: F401 - ensures repo root is on sys.path

    _engines_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "shiel",
        "runtime",
        "engines.py",
    )
    _spec = importlib.util.spec_from_file_location("shiel_runtime_engines", _engines_path)
    _mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    ExternalEndpointWorker = _mod.ExternalEndpointWorker
    LlamaRouterWorker = _mod.LlamaRouterWorker
    StandaloneProcessWorker = _mod.StandaloneProcessWorker
    WorkerFactory = _mod.WorkerFactory
    build_llama_preset_ini = _mod.build_llama_preset_ini
    create_worker_for_spec = _mod.create_worker_for_spec
    pick_free_port = _mod.pick_free_port
    default_cache_ram_mib = _mod.default_cache_ram_mib


class _FakeProc:
    def __init__(self, pid=12345, exit_after_terminate=True):
        self.pid = pid
        self._returncode = None
        self.exit_after_terminate = exit_after_terminate
        self.terminated = False
        self.killed = False
        self.wait_timeouts = []

    def poll(self):
        return self._returncode

    def terminate(self):
        self.terminated = True
        if self.exit_after_terminate:
            self._returncode = 0

    def kill(self):
        self.killed = True
        self._returncode = -9

    def wait(self, timeout=None):
        self.wait_timeouts.append(timeout)
        if self._returncode is None:
            raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout)
        return self._returncode


def _make_spec(**overrides):
    base = {
        "id": "qwen3-8b",
        "name": "Qwen3 8B",
        "engine": "llama",
        "path": "/models/qwen3-8b.gguf",
        "mmproj": "",
        "lora": {},
        "ctx": 32768,
        "parallel": 2,
        "load_mode": "mmap",
        "est_vram_gb": 6.0,
        "est_ram_gb": 0.0,
        "est_total_gb": 6.0,
        "pinned": False,
        "vision": False,
        "hybrid_ssm": False,
        "slot_save": True,
        "extra_args": [],
        "upstream_url": "",
        "api_key": "",
        "pack_meta": {},
    }
    base.update(overrides)
    return base


class TestHelpers(unittest.TestCase):
    def test_pick_free_port(self):
        port = pick_free_port("127.0.0.1")
        self.assertIsInstance(port, int)
        self.assertGreater(port, 0)
        self.assertLessEqual(port, 65535)

    def test_build_llama_preset_ini_fields_and_sanitization(self):
        full_attn = types.SimpleNamespace(**_make_spec(
            id="qwen-full",
            path="/models/full.gguf",
            mmproj="/models/full-mmproj.gguf",
            lora={"path": "/loras/style.gguf", "scale": 0.75},
            ctx=8192,
            parallel=2,
            load_mode="mlock",  # must NEVER be emitted!
            hybrid_ssm=False,
            slot_save=True,
        ))
        ssm_model = _make_spec(
            id="qwen-ssm",
            path="/models/ssm.gguf",
            ctx=16384,
            parallel=1,
            load_mode="dio",
            hybrid_ssm=True,
            slot_save=True,  # must still omit slot-save-path!
        )
        non_llama = _make_spec(id="strata-only", engine="strata", path="/models/m.strata")

        ini = build_llama_preset_ini(
            [full_attn, ssm_model, non_llama],
            slot_save_dir="/var/lib/shiel/slots",
            sleep_idle_s=300,
        )
        self.assertNotIn("mlock", ini)
        self.assertIn("sleep-idle-seconds = 300", ini)

        cp = configparser.ConfigParser()
        cp.read_string(ini)
        self.assertIn("global", cp)
        self.assertIn("qwen-full", cp)
        self.assertIn("qwen-ssm", cp)
        self.assertNotIn("strata-only", cp)

        s_full = cp["qwen-full"]
        self.assertEqual(s_full["model"], "/models/full.gguf")
        self.assertEqual(s_full["mmproj"], "/models/full-mmproj.gguf")
        self.assertEqual(s_full["ctx-size"], "16384")
        self.assertEqual(s_full["parallel"], "2")
        self.assertEqual(s_full["load-mode"], "mmap")
        self.assertEqual(s_full["flash-attn"], "on")
        self.assertEqual(s_full["jinja"], "true")
        self.assertEqual(s_full["kv-unified"], "true")
        self.assertEqual(s_full["lora-scaled"], "/loras/style.gguf:0.75")
        self.assertEqual(s_full["slot-save-path"], "/var/lib/shiel/slots")

        s_ssm = cp["qwen-ssm"]
        self.assertEqual(s_ssm["load-mode"], "dio")
        self.assertNotIn("slot-save-path", s_ssm)

    def test_preset_ini_carries_kv_cache_types(self):
        ini = build_llama_preset_ini([
            _make_spec(id="a"),
            _make_spec(id="b", kv_type="f16"),
            _make_spec(id="c", extra_args=["-ctk", "q4_0", "--cache-type-v=q5_1"]),
        ])
        cp = configparser.ConfigParser()
        cp.read_string(ini)
        self.assertEqual((cp["a"]["cache-type-k"], cp["a"]["cache-type-v"]), ("q8_0", "q8_0"))
        self.assertEqual((cp["b"]["cache-type-k"], cp["b"]["cache-type-v"]), ("f16", "f16"))
        self.assertEqual((cp["c"]["cache-type-k"], cp["c"]["cache-type-v"]), ("q4_0", "q4_0"))   # mixed types: K wins


class TestLaunchSpecKvCache(unittest.TestCase):
    def _argv(self, **over):
        worker = StandaloneProcessWorker(llama_bin="/opt/bin/llama-server", paths={
            "app_dir": "/a", "bin_dir": "/a/bin", "config_dir": "/a/config", "models_dir": "/a/models"})
        return worker._build_launch_spec(_make_spec(**over), 21001)["argv"]

    def test_default_is_q8_0(self):
        argv = self._argv()
        self.assertEqual(argv[argv.index("-ctk") + 1], "q8_0")
        self.assertEqual(argv[argv.index("-ctv") + 1], "q8_0")

    def test_kv_type_f16_opts_out_of_quantizing(self):
        argv = self._argv(kv_type="f16")
        self.assertEqual(argv[argv.index("-ctk") + 1], "f16")
        self.assertEqual(argv[argv.index("-ctv") + 1], "f16")

    def test_extra_args_win_without_duplicates(self):
        argv = self._argv(extra_args=["-ctk", "q4_0", "-ctv", "q4_0"])
        self.assertEqual(argv.count("-ctk"), 1)
        self.assertEqual(argv.count("-ctv"), 1)
        self.assertEqual(argv[argv.index("-ctk") + 1], "q4_0")
        argv = self._argv(extra_args=["--cache-type-k=q4_0", "--cache-type-v", "q4_0"])
        self.assertNotIn("-ctk", argv)
        self.assertNotIn("-ctv", argv)
        self.assertEqual(argv.count("--cache-type-v"), 1)
        # one side only: the other follows it, never the default
        argv = self._argv(extra_args=["-ctk", "q4_0"])
        self.assertEqual(argv.count("-ctk"), 1)
        self.assertEqual(argv[argv.index("-ctv") + 1], "q4_0")
        argv = self._argv(kv_type="f16", extra_args=["--cache-type-v=q8_0"])
        self.assertEqual(argv[argv.index("-ctk") + 1], "q8_0")

    def test_mixed_extra_args_use_k_for_both(self):
        argv = self._argv(extra_args=["-ctk", "f16", "--cache-type-v", "q8_0", "--foo"])
        self.assertEqual(argv[argv.index("-ctk") + 1], "f16")
        self.assertEqual(argv.count("-ctv"), 1)
        self.assertEqual(argv[argv.index("-ctv") + 1], "f16")
        self.assertNotIn("--cache-type-v", argv)
        self.assertNotIn("q8_0", argv)
        self.assertIn("--foo", argv)


class TestLlamaRouterWorker(unittest.TestCase):
    def test_router_lifecycle_load_unload_and_slots(self):
        spawned = []
        http_calls = []
        model_polls = {"qwen-full": 0}

        def fake_popen(argv, env=None, cwd=None):
            proc = _FakeProc(pid=4242)
            spawned.append({"argv": argv, "env": env, "cwd": cwd, "proc": proc})
            return proc

        def fake_http(method, url, payload, headers, timeout):
            http_calls.append((method, url, payload, headers))
            if url.endswith("/health"):
                return 200, {"status": "ok"}
            if method == "POST" and url.endswith("/models/load"):
                return 200, {"success": True}
            if method == "GET" and url.endswith("/models"):
                model_polls["qwen-full"] += 1
                state = "loading" if model_polls["qwen-full"] == 1 else "loaded"
                return 200, {"data": [{"id": "qwen-full", "status": {"value": state}}]}
            if method == "POST" and url.endswith("/models/unload"):
                return 200, {"success": True}
            if method == "POST" and "/slots/" in url:
                return 200, {"ok": True}
            return 404, {}

        with tempfile.TemporaryDirectory() as td:
            ini_path = os.path.join(td, "preset.ini")
            key_file = os.path.join(td, "api-key")
            with open(key_file, "w", encoding="utf-8") as f:
                f.write("secret-token\n")

            worker = LlamaRouterWorker(
                llama_bin="/opt/llama/llama-server",
                host="127.0.0.1",
                port=18080,
                ini_path=ini_path,
                models_max=3,
                api_key_file=key_file,
                slot_save_dir="/tmp/slots",
                sleep_idle_s=600,
                popen_fn=fake_popen,
                http_fn=fake_http,
                sleep_fn=lambda _: None,
                poll_interval_s=0.0,
            )

            full_spec = _make_spec(id="qwen-full", hybrid_ssm=False, slot_save=True)
            ssm_spec = _make_spec(id="qwen-ssm", hybrid_ssm=True, slot_save=True)

            base_url = worker.ensure_running([full_spec, ssm_spec])
            self.assertEqual(base_url, "http://127.0.0.1:18080")
            self.assertEqual(len(spawned), 1)
            argv = spawned[0]["argv"]
            self.assertIn("--no-models-autoload", argv)
            self.assertIn("--models-preset", argv)
            self.assertIn(ini_path, argv)
            self.assertIn("--models-max", argv)
            self.assertIn("3", argv)
            self.assertIn("--api-key-file", argv)
            self.assertIn(key_file, argv)
            self.assertIn("--slot-save-path", argv)
            self.assertIn("--sleep-idle-seconds", argv)
            self.assertTrue(os.path.isfile(ini_path))

            # Load full-attention model -> polls until "loaded"
            url = worker.load_model(full_spec, timeout_s=5.0)
            self.assertEqual(url, "http://127.0.0.1:18080")
            self.assertEqual(worker.endpoint_url("qwen-full"), "http://127.0.0.1:18080")
            self.assertEqual(worker.pid("qwen-full"), 4242)
            self.assertTrue(worker.health("qwen-full"))

            load_calls = [c for c in http_calls if c[1].endswith("/models/load")]
            self.assertEqual(len(load_calls), 1)
            self.assertEqual(load_calls[0][2], {"model": "qwen-full"})
            self.assertEqual(load_calls[0][3].get("Authorization"), "Bearer secret-token")

            # Slot save / restore allowed on full-attention model
            self.assertTrue(worker.save_slot("qwen-full", 0, "slot0.bin"))
            self.assertTrue(worker.restore_slot("qwen-full", 0, "slot0.bin"))
            slot_calls = [c for c in http_calls if "/slots/0" in c[1]]
            self.assertEqual(len(slot_calls), 2)
            self.assertIn("action=save", slot_calls[0][1])
            self.assertEqual(slot_calls[0][2], {"filename": "slot0.bin", "model": "qwen-full"})
            self.assertEqual(slot_calls[0][3].get("Authorization"), "Bearer secret-token")
            self.assertIn("action=restore", slot_calls[1][1])

            # Slot save / restore strictly refused on hybrid_ssm=True model
            before_count = len(http_calls)
            self.assertFalse(worker.save_slot("qwen-ssm", 0, "ssm.bin"))
            self.assertFalse(worker.restore_slot("qwen-ssm", 0, "ssm.bin"))
            self.assertEqual(len(http_calls), before_count)

            # Unload
            self.assertTrue(worker.unload_model("qwen-full"))
            self.assertIsNone(worker.endpoint_url("qwen-full"))
            unload_calls = [c for c in http_calls if c[1].endswith("/models/unload")]
            self.assertEqual(len(unload_calls), 1)
            self.assertEqual(unload_calls[0][2], {"model": "qwen-full"})

            # Sleep / wake round-trip via router unload/load
            model_polls["qwen-full"] = 0
            woken_url = worker.wake_model("qwen-full")
            self.assertEqual(woken_url, "http://127.0.0.1:18080")
            self.assertTrue(worker.sleep_model("qwen-full"))
            self.assertIsNone(worker.endpoint_url("qwen-full"))

            # Stop all
            worker.stop_all()
            self.assertTrue(spawned[0]["proc"].terminated)
            self.assertIsNone(worker.pid("qwen-full"))

    def test_router_load_error_raises(self):
        def fake_popen(argv, env=None, cwd=None):
            return _FakeProc(pid=4343)

        def fake_http(method, url, payload, headers, timeout):
            if url.endswith("/health"):
                return 200, {"status": "ok"}
            if url.endswith("/models/load"):
                return 200, {"ok": True}
            if url.endswith("/models"):
                return 200, {"data": [{"id": "bad-model", "status": {"value": "failed"}}]}
            return 404, {}

        with tempfile.TemporaryDirectory() as td:
            worker = LlamaRouterWorker(
                ini_path=os.path.join(td, "p.ini"),
                port=18081,
                popen_fn=fake_popen,
                http_fn=fake_http,
                sleep_fn=lambda _: None,
                poll_interval_s=0.0,
            )
            with self.assertRaises(RuntimeError):
                worker.load_model(_make_spec(id="bad-model"), timeout_s=2.0)
            worker.stop_all()


class TestStandaloneProcessWorker(unittest.TestCase):
    def test_multi_engine_argv_and_ephemeral_ports(self):
        spawned = []
        ports_iter = iter([21001, 21002, 21003, 21004])

        def fake_popen(argv, env=None, cwd=None):
            proc = _FakeProc(pid=5000 + len(spawned))
            spawned.append({"argv": argv, "env": env, "cwd": cwd, "proc": proc})
            return proc

        def fake_http(method, url, payload, headers, timeout):
            return 200, {"status": "ok"}

        with tempfile.TemporaryDirectory() as td:
            paths = {
                "app_dir": td,
                "bin_dir": os.path.join(td, "bin"),
                "config_dir": os.path.join(td, "config"),
                "models_dir": os.path.join(td, "models"),
            }
            worker = StandaloneProcessWorker(
                llama_bin="/opt/bin/llama-server",
                strata_bin="/opt/bin/strata-server",
                basalt_bin="/opt/bin/basalt",
                radiance_bin="/opt/bin/radiance",
                paths=paths,
                slot_save_dir="/tmp/slots",
                sleep_idle_s=120,
                popen_fn=fake_popen,
                http_fn=fake_http,
                port_fn=lambda host: next(ports_iter),
                sleep_fn=lambda _: None,
                poll_interval_s=0.0,
            )

            # 1. llama (with mlock sanitized -> mmap, and hybrid_ssm=True suppressing slot-save-path)
            llama_spec = _make_spec(
                id="m-llama",
                engine="llama",
                path="/models/m.gguf",
                mmproj="/models/mm.gguf",
                lora={"path": "/loras/l.gguf", "scale": 1.0},
                ctx=4096,
                parallel=2,
                load_mode="mlock",
                hybrid_ssm=True,
                slot_save=True,
                extra_args=["--threads", "8"],
            )
            u_llama = worker.load_model(llama_spec)
            self.assertEqual(u_llama, "http://127.0.0.1:21001")
            argv_llama = spawned[0]["argv"]
            self.assertEqual(argv_llama[0], "/opt/bin/llama-server")
            self.assertIn("-c", argv_llama)
            self.assertEqual(argv_llama[argv_llama.index("-c") + 1], "8192")
            self.assertEqual(argv_llama[argv_llama.index("--load-mode") + 1], "mmap")
            self.assertNotIn("mlock", argv_llama)
            self.assertNotIn("--slot-save-path", argv_llama)
            self.assertIn("--mmproj", argv_llama)
            self.assertIn("--lora-scaled", argv_llama)
            self.assertIn("/loras/l.gguf:1.0", argv_llama)
            self.assertIn("--sleep-idle-seconds", argv_llama)
            self.assertIn("--threads", argv_llama)
            # Slot save refused because hybrid_ssm=True
            self.assertFalse(worker.save_slot("m-llama", 0, "a.bin"))

            # 2. strata
            strata_spec = _make_spec(
                id="m-strata",
                engine="strata",
                path="/models/qwen.strata",
                ctx=32768,
                parallel=2,
                pack_meta={"ple_path": "/models/ple.gguf"},
            )
            u_strata = worker.load_model(strata_spec)
            self.assertEqual(u_strata, "http://127.0.0.1:21002")
            argv_strata = spawned[1]["argv"]
            self.assertEqual(argv_strata[0], "/opt/bin/strata-server")
            self.assertIn("--pack", argv_strata)
            self.assertIn("21002", argv_strata)
            self.assertIn("--ple-gguf", argv_strata)
            self.assertFalse(worker.save_slot("m-strata", 0, "strata.bin"))

            # 3. basalt
            basalt_spec = _make_spec(
                id="m-basalt",
                engine="basalt",
                path="/models/qwen.basalt",
                ctx=16384,
                parallel=1,
            )
            u_basalt = worker.load_model(basalt_spec)
            self.assertEqual(u_basalt, "http://127.0.0.1:21003")
            argv_basalt = spawned[2]["argv"]
            self.assertEqual(argv_basalt[0], "/opt/bin/basalt")
            self.assertEqual(argv_basalt[1], "serve")
            self.assertIn("--config", argv_basalt)
            self.assertTrue(os.path.isfile(argv_basalt[argv_basalt.index("--config") + 1]))

            # 4. radiance (vulkan backend)
            rad_spec = _make_spec(
                id="m-rad",
                engine="radiance",
                path="/models/qwen.rad",
                ctx=16384,
                parallel=2,
                pack_meta={"backend": "vulkan"},
            )
            u_rad = worker.load_model(rad_spec)
            self.assertEqual(u_rad, "http://127.0.0.1:21004")
            argv_rad = spawned[3]["argv"]
            self.assertEqual(argv_rad[0], "/opt/bin/radiance")
            self.assertEqual(argv_rad[1], "--config")
            self.assertTrue(os.path.isfile(argv_rad[2]))
            self.assertEqual(spawned[3]["env"].get("RADIANCE_BACKEND"), "vulkan")

            worker.stop_all()
            self.assertTrue(all(item["proc"].terminated for item in spawned))
            self.assertEqual(worker.procs, {})

    def test_sleep_wake_cuda_checkpoint_and_fallback(self):
        mem_events = []

        class FakeMemctl:
            def __init__(self, available=True):
                self.available = available

            def cuda_checkpoint_available(self):
                return self.available

            def cuda_checkpoint_suspend(self, pid):
                mem_events.append(("suspend", pid))
                return True

            def prepare_sleep_reclaim(self, pid):
                mem_events.append(("reclaim", pid))

            def cuda_checkpoint_resume(self, pid):
                mem_events.append(("resume", pid))
                return True

        spawned = []
        ports = iter([22001, 22002, 22003])

        def fake_popen(argv, env=None, cwd=None):
            # second process tests SIGKILL fallback if terminate doesn't exit
            exit_on_term = len(spawned) != 1
            proc = _FakeProc(pid=7000 + len(spawned), exit_after_terminate=exit_on_term)
            spawned.append(proc)
            return proc

        def fake_http(method, url, payload, headers, timeout):
            return 200, {"status": "ok"}

        # Case A: cuda-checkpoint available -> suspend + reclaim + resume
        memctl = FakeMemctl(available=True)
        worker = StandaloneProcessWorker(
            memctl=memctl,
            popen_fn=fake_popen,
            http_fn=fake_http,
            port_fn=lambda _: next(ports),
            sleep_fn=lambda _: None,
            poll_interval_s=0.0,
        )
        spec = _make_spec(id="m1", engine="llama", slot_save=True, hybrid_ssm=False)
        url = worker.load_model(spec)
        self.assertEqual(url, "http://127.0.0.1:22001")
        self.assertTrue(worker.save_slot("m1", 1, "s1.bin"))
        self.assertTrue(worker.restore_slot("m1", 1, "s1.bin"))

        self.assertTrue(worker.sleep_model("m1"))
        self.assertTrue(worker.procs["m1"]["checkpointed"])
        self.assertFalse(spawned[0].terminated)
        self.assertIsNone(worker.endpoint_url("m1"))
        self.assertEqual(mem_events, [("suspend", 7000), ("reclaim", 7000)])

        resumed_url = worker.wake_model("m1")
        self.assertEqual(resumed_url, "http://127.0.0.1:22001")
        self.assertFalse(worker.procs["m1"]["checkpointed"])
        self.assertEqual(worker.endpoint_url("m1"), "http://127.0.0.1:22001")
        self.assertEqual(
            mem_events,
            [("suspend", 7000), ("reclaim", 7000), ("resume", 7000)],
        )

        # Case B: cuda-checkpoint unavailable -> unload fallback (terminate -> wait -> kill)
        memctl.available = False
        spec2 = _make_spec(id="m2", engine="llama")
        worker.load_model(spec2)
        self.assertTrue(worker.sleep_model("m2"))
        self.assertNotIn("m2", worker.procs)
        self.assertTrue(spawned[1].terminated)
        self.assertTrue(spawned[1].killed)

        # Waking unloaded model cold-loads it on a fresh port
        woken_url = worker.wake_model("m2")
        self.assertEqual(woken_url, "http://127.0.0.1:22003")

        # Case C: ActionResult(ok=False) from cuda_checkpoint_suspend falls back to unload
        memctl.available = True
        memctl.cuda_checkpoint_suspend = lambda pid: types.SimpleNamespace(ok=False, detail="unsupported")
        self.assertTrue(worker.sleep_model("m2"))
        self.assertNotIn("m2", worker.procs)
        worker.stop_all()


class TestStandaloneEngineLogs(unittest.TestCase):
    def test_log_dir_sends_engine_output_to_a_per_model_file(self):
        calls = []

        def fake_popen(argv, env=None, cwd=None, log_path=None):
            calls.append(log_path)
            return _FakeProc(pid=6100 + len(calls))

        worker = StandaloneProcessWorker(
            llama_bin="/opt/bin/llama-server",
            log_dir="/var/log/shiel-engines",
            popen_fn=fake_popen,
            http_fn=lambda *a: (200, {"status": "ok"}),
            port_fn=lambda host: 21100,
            sleep_fn=lambda _: None,
            poll_interval_s=0.0,
        )
        worker.load_model(_make_spec(id="qwen3.8/27b:Q5", engine="llama", path="/m.gguf"), timeout_s=1.0)
        self.assertEqual(calls, [os.path.join("/var/log/shiel-engines", "qwen3.8_27b_Q5.log")])
        worker.stop_all()

    def test_without_log_dir_popen_gets_no_log_path(self):
        def fake_popen(argv, env=None, cwd=None):  # the old signature keeps working
            return _FakeProc(pid=6200)

        worker = StandaloneProcessWorker(
            popen_fn=fake_popen,
            http_fn=lambda *a: (200, {"status": "ok"}),
            port_fn=lambda host: 21101,
            sleep_fn=lambda _: None,
            poll_interval_s=0.0,
        )
        worker.load_model(_make_spec(id="m", engine="llama", path="/m.gguf"), timeout_s=1.0)
        worker.stop_all()

    def test_factory_passes_log_dir_to_standalone_worker(self):
        factory = WorkerFactory(log_dir="/tmp/eng-logs", llama_bin="/opt/llama-server")
        worker = factory.worker_for_spec(_make_spec(id="ll", engine="llama"))
        self.assertEqual(worker.log_dir, "/tmp/eng-logs")
        self.assertEqual(worker.llama_bin, "/opt/llama-server")


class TestExternalEndpointWorker(unittest.TestCase):
    def test_external_worker_non_destructive(self):
        calls = []

        def fake_http(method, url, payload, headers, timeout):
            calls.append((method, url, headers))
            if url.endswith("/health"):
                return 404, {}
            if url.endswith("/v1/models"):
                return 200, {"data": [{"id": "ollama-qwen"}]}
            return 500, {}

        worker = ExternalEndpointWorker(http_fn=fake_http)
        spec = _make_spec(
            id="ollama-qwen",
            engine="external",
            upstream_url="http://127.0.0.1:11434/",
            api_key="ext-key",
        )
        url = worker.load_model(spec)
        self.assertEqual(url, "http://127.0.0.1:11434")
        self.assertEqual(worker.endpoint_url("ollama-qwen"), "http://127.0.0.1:11434")
        self.assertIsNone(worker.pid("ollama-qwen"))
        self.assertTrue(worker.health("ollama-qwen"))
        self.assertEqual(calls[-1][2].get("Authorization"), "Bearer ext-key")

        before = len(calls)
        self.assertTrue(worker.unload_model("ollama-qwen"))
        self.assertIsNone(worker.endpoint_url("ollama-qwen"))
        worker.stop_all()
        self.assertEqual(len(calls), before)


class TestWorkerFactory(unittest.TestCase):
    def test_create_worker_for_spec_and_factory(self):
        ext_spec = _make_spec(id="ext", engine="external", upstream_url="http://127.0.0.1:9999")
        llama_spec = _make_spec(id="ll", engine="llama")
        strata_spec = _make_spec(id="st", engine="strata")

        self.assertIsInstance(
            create_worker_for_spec(ext_spec, use_llama_router=True),
            ExternalEndpointWorker,
        )
        self.assertIsInstance(
            create_worker_for_spec(llama_spec, use_llama_router=True),
            LlamaRouterWorker,
        )
        self.assertIsInstance(
            create_worker_for_spec(llama_spec, use_llama_router=False),
            StandaloneProcessWorker,
        )
        self.assertIsInstance(
            create_worker_for_spec(strata_spec, use_llama_router=True),
            StandaloneProcessWorker,
        )

        factory = WorkerFactory(use_llama_router=True)
        w1 = factory.worker_for_spec(llama_spec)
        w2 = factory.worker_for_spec(_make_spec(id="ll2", engine="llama"))
        self.assertIs(w1, w2)
        self.assertIsInstance(w1, LlamaRouterWorker)
        self.assertIsInstance(factory.worker_for_spec(strata_spec), StandaloneProcessWorker)
        self.assertIsInstance(factory.worker_for_spec(ext_spec), ExternalEndpointWorker)
        factory.stop_all()


class TestCacheRam(unittest.TestCase):
    PATHS = {"app_dir": "/a", "bin_dir": "/a/bin", "config_dir": "/a/config", "models_dir": "/a/models"}

    @staticmethod
    def _memctl(total_gb):
        return types.SimpleNamespace(snapshot=lambda: types.SimpleNamespace(total_ram_gb=total_gb))

    def _argv(self, memctl=None, cache_ram_mib=None, **over):
        worker = StandaloneProcessWorker(
            llama_bin="/opt/bin/llama-server", paths=self.PATHS, memctl=memctl, cache_ram_mib=cache_ram_mib)
        return worker._build_launch_spec(_make_spec(**over), 21001)["argv"]

    def test_table_boundaries(self):
        for gb, want in ((0, None), (-1, None), (8, 512), (11.9, 512), (12, 2048), (16, 2048), (24, 2048),
                         (28, 4096), (32, 4096), (36, 4096), (56, None), (64, None)):
            self.assertEqual(default_cache_ram_mib(gb), want, gb)

    def test_small_machine_gets_cap(self):
        argv = self._argv(self._memctl(8.0))
        self.assertEqual(argv[argv.index("--cache-ram") + 1], "512")
        self.assertLess(argv.index("-ctk"), argv.index("--cache-ram"))

    def test_big_machine_or_unknown_ram_gets_no_flag(self):
        self.assertNotIn("--cache-ram", self._argv(self._memctl(64.0)))
        self.assertNotIn("--cache-ram", self._argv(None))

    def test_memctl_failure_means_no_flag(self):
        def boom():
            raise RuntimeError("no snapshot")
        self.assertNotIn("--cache-ram", self._argv(types.SimpleNamespace(snapshot=boom)))

    def test_extra_args_win_without_duplicates(self):
        mc = self._memctl(8.0)
        argv = self._argv(mc, extra_args=["--cache-ram", "1024"])
        self.assertEqual(argv.count("--cache-ram"), 1)
        self.assertEqual(argv[argv.index("--cache-ram") + 1], "1024")
        argv = self._argv(mc, extra_args=["-cram", "1024"])
        self.assertNotIn("--cache-ram", argv)
        self.assertEqual(argv.count("-cram"), 1)
        argv = self._argv(mc, extra_args=["--cache-ram=1024"])
        self.assertNotIn("--cache-ram", argv)

    def test_policy_override_passes_through(self):
        argv = self._argv(self._memctl(8.0), cache_ram_mib=-1)
        self.assertEqual(argv[argv.index("--cache-ram") + 1], "-1")
        argv = self._argv(self._memctl(64.0), cache_ram_mib=0)
        self.assertEqual(argv[argv.index("--cache-ram") + 1], "0")
        argv = self._argv(None, cache_ram_mib=1536)
        self.assertEqual(argv[argv.index("--cache-ram") + 1], "1536")

    def test_other_engines_get_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = {k: os.path.join(tmp, k) for k in self.PATHS}
            for engine in ("strata", "basalt", "radiance"):
                worker = StandaloneProcessWorker(paths=paths, memctl=self._memctl(8.0))
                argv = worker._build_launch_spec(_make_spec(engine=engine), 21001)["argv"]
                self.assertNotIn("--cache-ram", argv, engine)

    def test_router_gets_server_wide_cap(self):
        spawned = []

        def fake_popen(argv, env=None, cwd=None):
            spawned.append(argv)
            return _FakeProc(pid=1)

        router = LlamaRouterWorker(
            memctl=self._memctl(16.0), popen_fn=fake_popen, port=21000,
            http_fn=lambda *a, **k: (200, {"status": "ok"}))
        router.ensure_running([_make_spec(id="ll")])
        argv = spawned[0]
        self.assertEqual(argv[argv.index("--cache-ram") + 1], "2048")
        router.stop_all()

    def test_factory_forwards_to_llama_workers_only(self):
        factory = WorkerFactory(memctl=self._memctl(8.0), cache_ram_mib=-1)
        worker = factory.worker_for_spec(_make_spec(id="ll"))
        self.assertEqual(worker.cache_ram_mib, -1)
        self.assertIsInstance(
            factory.worker_for_spec(_make_spec(id="ext", engine="external", upstream_url="http://127.0.0.1:9")),
            ExternalEndpointWorker)


if __name__ == "__main__":
    unittest.main()
