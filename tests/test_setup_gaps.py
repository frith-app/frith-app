"""Setup wizard: the SearXNG address, Qwen Code's settings.json and the Unfiltered adapter step.
Run:  venv/bin/python -m unittest discover tests"""
import copy
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
import hwprobe  # noqa: E402
import lora_gguf  # noqa: E402
import setup_apply  # noqa: E402
import setup_plan  # noqa: E402
from shiel.chat import tools  # noqa: E402
import test_lora_gguf as lg  # noqa: E402

CATALOG = hwprobe.load_catalog()
ADAPTER = {"repo": "someone/qwen4-unfiltered-lora", "file": "gguf/unfiltered.gguf", "sha256": "ab" * 32, "gb": 0.4}


def _probe():
    return {
        "name": "Apple M1 Max, 64 GB", "os": "macOS 26.1", "osKind": "mac", "arch": "arm64", "host": "mac",
        "ip": "192.168.1.20", "disk": 400.0, "accel": "mac", "llamaTarget": "mac-arm64",
        "llama": {"build": "macOS arm64, Metal", "mb": 34}, "svc": "launchd agent", "svcPath": "",
        "pools": [{"id": "main", "label": "Unified memory", "gb": 64.0, "sys": 8.0}],
        "has": {"node": True, "docker": True}, "details": {}, "ollamaTags": [], "tailscaleDns": "",
        "defaults": {"model": "qwen4-35b-a3b", "ctx": 64, "parallel": 2, "images": [], "comfy": "install"},
    }


def _choices(**kw):
    c = {"access": "local", "backend": "managed", "model": "qwen4-35b-a3b", "quant": "Q4_K_M", "ctx": 64,
         "parallel": 2, "vision": False, "lora": False, "wantImages": False, "images": [], "code": False,
         "search": "builtin", "braveKey": "", "searxUrl": "", "api": False, "autostart": False, "useLocal": False}
    c.update(kw)
    return c


def _catalog_with_adapter():
    cat = copy.deepcopy(CATALOG)
    m = next(x for x in cat["chat_models"] if x["id"] == "qwen4-35b-a3b")
    m["lora_adapter"] = dict(ADAPTER)
    return cat


class Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        d = self.td.name
        self.paths = setup_apply.default_paths(app_dir=d, config_dir=os.path.join(d, "cfg"), home=d)

    def job(self, choices, catalog=CATALOG, downloader=None, run_cmd=None, probe=None):
        pr = probe or _probe()
        plan = setup_plan.build_plan(pr, choices, catalog)
        return setup_apply.InstallJob(plan, pr, catalog, paths=self.paths, downloader=downloader,
                                      run_cmd=run_cmd), plan

    def write_config(self, job, plan):
        p = next(a["params"] for a in plan["actions"] if a["kind"] == "write_config")
        job._do_write_config(0, p)
        with open(os.path.join(self.paths["config_dir"], "webui.json")) as f:
            return json.load(f)


class SearxUrl(Base):
    def test_normalize(self):
        n = setup_apply.normalize_searx_url
        self.assertEqual(n(" http://box:8888 "), "http://box:8888/search")
        self.assertEqual(n("https://s.example.com/"), "https://s.example.com/search")
        self.assertEqual(n("http://box:8888/search/"), "http://box:8888/search")
        self.assertEqual(n("HTTP://box/searx"), "http://box/searx/search")
        for bad in ("", "box:8888", "ftp://box/", "javascript:alert(1)", "http://"):
            self.assertEqual(n(bad), "", bad)

    def test_custom_address_is_saved(self):
        job, plan = self.job(_choices(search="searxng", searxUrl="http://10.0.0.5:8080"))
        self.assertNotIn("searxng_docker", [a["kind"] for a in plan["actions"]])
        self.assertEqual(self.write_config(job, plan)["searxng_url"], "http://10.0.0.5:8080/search")

    def test_docker_port_is_saved(self):
        job, plan = self.job(_choices(search="searxng"))
        step = next(a for a in plan["actions"] if a["kind"] == "searxng_docker")
        step["params"]["port"] = 8899
        job.items = [dict(i, params=step["params"]) if i["kind"] == "searxng_docker" else i for i in job.items]
        self.assertEqual(self.write_config(job, plan)["searxng_url"], "http://127.0.0.1:8899/search")

    def test_other_search_writes_nothing(self):
        job, plan = self.job(_choices(search="builtin"))
        self.assertNotIn("searxng_url", self.write_config(job, plan))

    def test_tools_takes_it_from_config(self):
        self.addCleanup(tools.configure, {})
        self.assertEqual(tools.configure({"searxng_url": "http://10.0.0.5:8080/search"}), "http://10.0.0.5:8080/search")
        self.assertEqual(tools.SEARXNG_URL, "http://10.0.0.5:8080/search")
        self.assertEqual(tools.configure({"searxng_url": "http://10.0.0.5:8080/"}), "http://10.0.0.5:8080/search")
        self.assertEqual(tools.configure({"searxng_url": "file:///etc/passwd"}), tools.DEFAULT_SEARXNG_URL)
        self.assertEqual(tools.configure({}), "http://127.0.0.1:8888/search")


class QwenCodeSettings(Base):
    def run_code_install(self, upstream="http://127.0.0.1:8080"):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(returncode=0, stdout="", stderr="")

        job, plan = self.job(_choices(code=True, codeHarness="qwen"), run_cmd=run)
        p = next(a["params"] for a in plan["actions"] if a["kind"] == "code_install")
        self.assertEqual(p, {"model_id": "qwen4-35b-a3b", "upstream": "http://127.0.0.1:8080"})
        p = dict(p, upstream=upstream)
        with mock.patch.object(setup_apply.shutil, "which", lambda n: "/usr/bin/" + n):
            job._do_code_install(0, p)
        self.assertEqual(calls[0][1:3], ["install", "--prefix"])
        with open(os.path.join(self.paths["qwen_home"], "settings.json")) as f:
            return json.load(f)

    def test_fresh_settings(self):
        doc = self.run_code_install()
        self.assertEqual(doc["security"]["auth"]["selectedType"], "openai")
        self.assertEqual(doc["modelProviders"]["openai"], [
            {"id": "qwen4-35b-a3b", "name": "Shiel", "baseUrl": "http://127.0.0.1:8080/v1", "envKey": "SHIEL_MODEL_KEY"}])
        self.assertEqual(doc["model"]["name"], "qwen4-35b-a3b")
        # subagent roles and their budget, as the web UI writes them at start
        self.assertIn("maxParallelAgents", doc["agents"])
        self.assertTrue(os.listdir(os.path.join(self.paths["qwen_home"], "agents")))

    def test_merges_into_existing_file(self):
        os.makedirs(self.paths["qwen_home"], exist_ok=True)
        with open(os.path.join(self.paths["qwen_home"], "settings.json"), "w") as f:
            json.dump({"theme": "dark", "security": {"auth": {"selectedType": "qwen-oauth", "other": 1}},
                       "modelProviders": {"openai": [{"id": "gpt-x", "baseUrl": "https://x/v1"},
                                                     {"id": "qwen4-35b-a3b", "baseUrl": "http://old/v1",
                                                      "generationConfig": {"timeout": 9}}],
                                          "anthropic": [{"id": "c"}]},
                       "model": {"name": "gpt-x", "maxSessionTurns": 50}}, f)
        doc = self.run_code_install(upstream="http://127.0.0.1:8081/")
        self.assertEqual(doc["theme"], "dark")
        self.assertEqual(doc["security"]["auth"], {"selectedType": "openai", "other": 1})
        self.assertEqual(doc["modelProviders"]["anthropic"], [{"id": "c"}])
        ids = [e["id"] for e in doc["modelProviders"]["openai"]]
        self.assertEqual(ids, ["gpt-x", "qwen4-35b-a3b"])
        mine = doc["modelProviders"]["openai"][1]
        self.assertEqual(mine["baseUrl"], "http://127.0.0.1:8081/v1")
        self.assertEqual(mine["envKey"], "SHIEL_MODEL_KEY")
        self.assertEqual(mine["generationConfig"], {"timeout": 9})
        self.assertEqual(doc["model"], {"name": "qwen4-35b-a3b", "maxSessionTurns": 50})

    def test_broken_file_is_not_clobbered(self):
        path = os.path.join(self.td.name, "settings.json")
        with open(path, "w") as f:
            f.write("{nope")
        with self.assertRaises(RuntimeError):
            setup_apply.merge_qwen_settings(path, "m", "http://127.0.0.1:8080")
        with open(path) as f:
            self.assertEqual(f.read(), "{nope")

    def test_cloudflare_admin_gets_code_mode(self):
        job, plan = self.job(_choices(code=True, access="cloudflare", cfDomain="t.cloudflareaccess.com",
                                      cfAud="a" * 64, cfAdmin="Me@Example.com"))
        webui = self.write_config(job, plan)
        self.assertEqual(webui["code_users"], ["Me@Example.com"])
        self.assertEqual(self.write_config(job, plan)["code_users"], ["Me@Example.com"])   # not added twice

    def test_no_code_users_without_code(self):
        job, plan = self.job(_choices(code=False, access="cloudflare", cfDomain="t", cfAud="a", cfAdmin="me@x.com"))
        self.assertNotIn("code_users", self.write_config(job, plan))


class UnfilteredAdapter(Base):
    def test_catalog_points_at_openuncensored(self):
        a = setup_plan.lora_adapter(next(m for m in CATALOG["chat_models"] if m["id"] == "qwen4-35b-a3b"))
        self.assertEqual(a["repo"], "OpenUncensored/Qwen4-35B-A3B-Uncensored-LoRA")
        self.assertEqual((a["file"], a["config"]), ("adapter_model.safetensors", "adapter_config.json"))
        self.assertEqual(len(a["sha256"]), 64)
        self.assertEqual(a["gguf"]["architecture"], "qwen4exp")
        self.assertEqual(a["gguf"]["ssm_heads"], {"k_heads": 16, "v_heads": 32, "head_dim": 128})
        for host in ("huggingface.co", "cdn-lfs.hf.co"):
            self.assertIn(host, CATALOG["allowed_hosts"])
        plan = setup_plan.build_plan(_probe(), _choices(lora=True), CATALOG)
        step = next(x for x in plan["actions"] if x["kind"] == "lora_download")
        self.assertEqual(step["params"]["config"], "adapter_config.json")
        self.assertEqual(step["params"]["gguf"], a["gguf"])
        wc = next(x["params"] for x in plan["actions"] if x["kind"] == "write_config")
        self.assertTrue(wc["llama_run"]["lora"])

    def test_no_adapter_no_step(self):
        model = next(m for m in CATALOG["chat_models"] if m["id"] == "qwen3-30b-a3b")
        self.assertIsNone(setup_plan.lora_adapter(model))
        plan = setup_plan.build_plan(_probe(), _choices(model="qwen3-30b-a3b", lora=True), CATALOG)
        self.assertNotIn("lora_download", [a["kind"] for a in plan["actions"]])
        wc = next(a["params"] for a in plan["actions"] if a["kind"] == "write_config")
        self.assertFalse(wc["llama_run"]["lora"])

    def test_adapter_step_only_when_opted_in(self):
        cat = _catalog_with_adapter()
        off = setup_plan.build_plan(_probe(), _choices(lora=False), cat)
        self.assertNotIn("lora_download", [a["kind"] for a in off["actions"]])
        on = setup_plan.build_plan(_probe(), _choices(lora=True, hfToken="hf_x"), cat)
        step = next(a for a in on["actions"] if a["kind"] == "lora_download")
        self.assertEqual(step["params"], {"model_id": "qwen4-35b-a3b", "repo": ADAPTER["repo"], "file": ADAPTER["file"],
                                          "sha256": ADAPTER["sha256"], "hf_token": "hf_x"})
        self.assertEqual(step["gb"], 0.4)

    def test_download_feeds_stack_and_llama_args(self):
        got = []

        def downloader(url, dest, expected_sha256=None, token="", on_progress=None, catalog=None):
            got.append((url, dest, expected_sha256, token))
            self.assertTrue(setup_plan.check_allowed_url(url, catalog))
            with open(dest, "wb") as f:
                f.write(b"GGUF")
            on_progress(1.0)

        job, plan = self.job(_choices(lora=True), catalog=_catalog_with_adapter(), downloader=downloader)
        idx = next(i for i, it in enumerate(job.items) if it["kind"] == "lora_download")
        job._do_lora_download(idx, job.items[idx]["params"])
        dest = os.path.join(self.paths["models_dir"], "qwen4-35b-a3b", "unfiltered.gguf")
        self.assertEqual(got, [("https://huggingface.co/someone/qwen4-unfiltered-lora/resolve/main/gguf/unfiltered.gguf",
                                dest, ADAPTER["sha256"], "")])
        self.assertEqual(job.state_ctx["lora_path"], dest)

        job.state_ctx.update(llama_bin="/bin/llama-server", model_path="/m/model.gguf")
        self.write_config(job, plan)
        with open(os.path.join(self.paths["config_dir"], "stack.json")) as f:
            stack = json.load(f)
        self.assertEqual(stack["lora_path"], dest)
        args = setup_apply.llama_server_args(stack, self.paths)
        self.assertEqual(args[args.index("--lora-scaled") + 1], dest + ":0")
        with open(os.path.join(self.paths["config_dir"], "llama-server.env")) as f:
            self.assertIn(f"--lora-scaled {dest}:0", f.read())

    def test_peft_adapter_is_converted_to_gguf(self):
        """The shipped catalog entry: download the safetensors and its config, convert, drop the sources."""
        got = []

        def downloader(url, dest, expected_sha256=None, token="", on_progress=None, catalog=None):
            got.append((url.rsplit("/", 1)[1], expected_sha256, token))
            self.assertTrue(setup_plan.check_allowed_url(url, catalog))
            if url.endswith("adapter_model.safetensors"):
                lg.write_safetensors(dest, lg.adapter_tensors())
            else:
                with open(dest, "w") as f:
                    json.dump({"r": 2, "lora_alpha": 2}, f)
            on_progress(1.0)

        cat = copy.deepcopy(CATALOG)
        m = next(x for x in cat["chat_models"] if x["id"] == "qwen4-35b-a3b")
        m["lora_adapter"]["gguf"]["ssm_heads"] = lg.META["ssm_heads"]  # the test adapter is tiny
        job, plan = self.job(_choices(lora=True, hfToken="hf_x"), catalog=cat, downloader=downloader)
        idx = next(i for i, it in enumerate(job.items) if it["kind"] == "lora_download")
        job._do_lora_download(idx, job.items[idx]["params"])
        folder = os.path.join(self.paths["models_dir"], "qwen4-35b-a3b")
        dest = os.path.join(folder, "unfiltered.gguf")
        self.assertEqual(got, [("adapter_model.safetensors", m["lora_adapter"]["sha256"], "hf_x"),
                               ("adapter_config.json", None, "hf_x")])
        self.assertEqual(job.state_ctx["lora_path"], dest)
        self.assertEqual(os.listdir(folder), ["unfiltered.gguf"])
        kv, tensors, _ = lg.read_gguf(dest)
        self.assertEqual((kv["general.architecture"], kv["general.type"]), ("qwen4exp", "adapter"))
        self.assertEqual(len(tensors), 8)
        self.assertEqual(job.items[idx]["p"], 1.0)

        job.state_ctx.update(llama_bin="/bin/llama-server", model_path="/m/model.gguf")
        self.write_config(job, plan)
        with open(os.path.join(self.paths["config_dir"], "stack.json")) as f:
            self.assertEqual(json.load(f)["lora_path"], dest)

    def test_unconvertible_adapter_fails_the_step_cleanly(self):
        def downloader(url, dest, expected_sha256=None, token="", on_progress=None, catalog=None):
            with open(dest, "wb") as f:
                f.write(b"<html>not a safetensors file</html>" if url.endswith(".safetensors") else b"{\"r\": 2}")

        job, _ = self.job(_choices(lora=True), downloader=downloader)
        idx = next(i for i, it in enumerate(job.items) if it["kind"] == "lora_download")
        with self.assertRaisesRegex(RuntimeError, "Could not convert"):
            job._do_lora_download(idx, job.items[idx]["params"])
        self.assertNotIn("lora_path", job.state_ctx)
        self.assertEqual(os.listdir(os.path.join(self.paths["models_dir"], "qwen4-35b-a3b")), [])

    def test_peft_adapter_needs_conversion_facts(self):
        job, _ = self.job(_choices())
        with self.assertRaisesRegex(RuntimeError, "does not say how to convert"):
            job._do_lora_download(0, {"model_id": "m", "repo": "a/b", "file": "adapter_model.safetensors"})

    def test_refuses_path_escape(self):
        job, _ = self.job(_choices())
        with self.assertRaises(RuntimeError):
            job._do_lora_download(0, {"model_id": "m", "repo": "a/b", "file": "../../x.gguf"})


class CodeHarnessSetupTests(Base):
    def test_native_harness_is_default_in_express_and_writes_config(self):
        ex = setup_plan.express_choices(_probe(), CATALOG)
        self.assertEqual(ex["codeHarness"], "native")

        c = _choices(code=True)
        job, plan = self.job(c)
        ids = [a["id"] for a in plan["actions"]]
        kinds = [a["kind"] for a in plan["actions"]]
        self.assertIn("native-code", ids)
        self.assertNotIn("code_install", kinds)
        self.assertNotIn("claude_install", kinds)
        self.assertIn("api", ids)
        svc_params = next(a["params"] for a in plan["actions"] if a["kind"] == "install_services")
        self.assertFalse(svc_params["code_qwen"])
        self.assertTrue(svc_params["api"])

        webui = self.write_config(job, plan)
        self.assertEqual(webui["code_agents"], {"enabled": ["native"], "default": "native"})
        self.assertTrue(os.path.exists(os.path.join(self.paths["config_dir"], "api-proxy.json")))

    def test_claude_harness_writes_config(self):
        probe = dict(_probe(), has={"claude": True}, details={"claude_bin": "/usr/local/bin/claude"})
        c = _choices(code=True, codeHarness="claude", claudeProvider="proxy")
        job, plan = self.job(c, probe=probe)
        kinds = [a["kind"] for a in plan["actions"]]
        self.assertIn("claude_setup", kinds)
        self.assertNotIn("code_install", kinds)
        self.assertIn("api", [a["id"] for a in plan["actions"]])
        svc_params = next(a["params"] for a in plan["actions"] if a["kind"] == "install_services")
        self.assertFalse(svc_params["code_qwen"])
        self.assertTrue(svc_params["api"])

        webui = self.write_config(job, plan)
        self.assertEqual(webui["code_agents"], {"enabled": ["claude"], "default": "claude"})
        self.assertEqual(webui["claude"]["provider"], "proxy")
        self.assertTrue(os.path.exists(os.path.join(self.paths["config_dir"], "api-proxy.json")))

    def test_both_and_custom_harnesses(self):
        c_both = _choices(code=True, codeHarness="both", claudeProvider="anthropic", claudeApiKey="sk-ant-123")
        job_b, plan_b = self.job(c_both)
        kinds_b = [a["kind"] for a in plan_b["actions"]]
        self.assertIn("claude_install", kinds_b)
        self.assertIn("code_install", kinds_b)
        wb = self.write_config(job_b, plan_b)
        self.assertEqual(wb["code_agents"], {"enabled": ["claude", "qwen"], "default": "claude"})
        self.assertEqual(wb["claude"], {"provider": "anthropic", "api_key": "sk-ant-123"})

        c_custom = _choices(code=True, codeHarness="custom", customAgentId="opencode",
                            customAgentLabel="OpenCode", customAgentCmd="opencode", customAgentArgs="acp")
        job_c, plan_c = self.job(c_custom)
        wc = self.write_config(job_c, plan_c)
        self.assertEqual(wc["code_agents"]["default"], "opencode")
        self.assertEqual(wc["code_agents"]["definitions"][0]["command"], "opencode")


if __name__ == "__main__":
    unittest.main()
