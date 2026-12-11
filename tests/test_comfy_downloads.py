"""Setup's ComfyUI image-model downloads: catalog sources, the plan's comfy_model_download step, and the step itself
(with a fake downloader; nothing touches the network)."""
import os
import sys
import tempfile
import unittest
import urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hermetic  # noqa: E402,F401
import hwprobe  # noqa: E402
import setup_apply  # noqa: E402
import setup_plan  # noqa: E402

CATALOG = hwprobe.load_catalog()

# The names imagegen.BUILTIN_MODELS loads from ComfyUI-Shared/models/<sub>/ (checkpoint/unet/clip/vae).
EXPECTED = {
    "wai": {"checkpoints/WAI-Nsfw-Illustrious-17.safetensors", "vae/sdxl-vae-fp16-fix.safetensors"},
    "flux2": {"diffusion_models/flux-2-klein-9b-fp8.safetensors", "text_encoders/qwen_3_8b_fp8mixed.safetensors",
              "vae/flux2-vae.safetensors"},
}


def _probe(accel):
    return {
        "name": "Test box", "os": "Ubuntu 24.04", "osKind": "linux", "arch": "x64", "host": "box", "ip": "127.0.0.1",
        "disk": 1000.0, "accel": accel, "llamaTarget": "linux-cpu", "llama": {"build": "x", "mb": 30},
        "torch": "PyTorch", "svc": "systemd user unit", "svcPath": "~/.config/systemd/user/shiel-app.service",
        "pools": [{"id": "vram", "label": "GPU memory", "gb": 24.0, "sys": 0.8},
                  {"id": "ram", "label": "System RAM", "gb": 64.0, "sys": 6.0}] if accel != "cpu" else
                 [{"id": "ram", "label": "System RAM", "gb": 64.0, "sys": 6.0}],
        "has": {}, "details": {}, "ollamaTags": [], "tailscaleDns": "",
        "defaults": {"model": "qwen3.5-4b", "ctx": 16, "parallel": 1, "images": [], "comfy": "install"},
    }


def _choices(probe, images, comfy="install", token="hf_testtoken123", licenses=None):
    c = setup_plan.express_choices(probe, CATALOG)
    c.update({"wantImages": True, "images": images, "comfy": comfy, "hfToken": token,
              "licenses": list(images) if licenses is None else licenses, "autostart": False})
    if comfy == "folder":
        c["comfyDir"] = "/nonexistent/ComfyUI"
    if comfy == "url":
        c["comfyUrl"] = "http://192.168.1.60:8188"
    return c


class TestCatalogSources(unittest.TestCase):
    def test_every_comfy_variant_has_downloads_matching_imagegen(self):
        seen = 0
        for im in CATALOG["image_models"]:
            for accel, v in im["variants"].items():
                if v.get("engine") != "comfy":
                    continue
                seen += 1
                dls = setup_plan.comfy_downloads(v)
                self.assertEqual(len(dls), len(v["comfy_downloads"]), f"{im['id']}/{accel} has an unsafe entry")
                self.assertEqual({d["dest"] for d in dls}, EXPECTED[im["id"]], f"{im['id']}/{accel}")
                for d in dls:
                    self.assertTrue(setup_plan.check_allowed_url(d["url"], CATALOG), d["url"])
                    self.assertGreater(d["bytes"], 100_000_000, d["dest"])
                    self.assertIn(d["auth"], (None, "hf", "civitai"))
                    if d["sha256"]:
                        self.assertRegex(d["sha256"], r"^[0-9a-f]{64}$")
                # the size the wizard shows is the sum of the files
                self.assertAlmostEqual(v["dl"], round(sum(d["bytes"] for d in dls) / 1e9, 1))
        self.assertEqual(seen, 5)   # wai cuda/rocm/cpu, flux2 cuda/rocm

    def test_gated_flux_file_needs_hf_auth(self):
        flux = next(im for im in CATALOG["image_models"] if im["id"] == "flux2")
        unet = next(d for d in flux["variants"]["cuda"]["comfy_downloads"] if d["dest"].startswith("diffusion_models/"))
        self.assertEqual(unet["auth"], "hf")
        self.assertIn("black-forest-labs/FLUX.2-klein-9b-fp8", unet["url"])


class TestPlan(unittest.TestCase):
    def _img_actions(self, plan):
        return {a["id"]: a for a in plan["actions"] if a["id"].startswith("img-")}

    def test_cuda_and_rocm_plan_download_all_files(self):
        for accel in ("cuda", "rocm"):
            probe = _probe(accel)
            c = _choices(probe, ["wai", "flux2"])
            self.assertEqual(setup_plan.validate_choices(probe, c, CATALOG), "")
            acts = self._img_actions(setup_plan.build_plan(probe, c, CATALOG))
            self.assertEqual(set(acts), {"img-wai", "img-flux2"})
            for mid, a in ((m[4:], a) for m, a in acts.items()):
                self.assertEqual(a["kind"], "comfy_model_download")
                dls = a["params"]["downloads"]
                self.assertEqual({d["dest"] for d in dls}, EXPECTED[mid])
                self.assertEqual(a["gb"], round(sum(d["bytes"] for d in dls) / 1e9, 1))
                self.assertGreater(a["gb"], 5)
                self.assertTrue(a["params"]["license_accepted"])
            self.assertEqual(acts["img-flux2"]["params"]["hf_token"], "hf_testtoken123")
            self.assertEqual(acts["img-wai"]["params"]["hf_token"], "")   # no gated file: the token isn't passed
            self.assertIn("FLUX.2-klein-9b-fp8", acts["img-flux2"]["params"]["license_page"])
            self.assertAlmostEqual(acts["img-wai"]["gb"], 7.3)
            self.assertAlmostEqual(acts["img-flux2"]["gb"], 18.4)

    def test_cpu_plan_and_folder_mode(self):
        probe = _probe("cpu")
        acts = self._img_actions(setup_plan.build_plan(probe, _choices(probe, ["wai"], comfy="folder"), CATALOG))
        self.assertEqual(acts["img-wai"]["kind"], "comfy_model_download")
        self.assertEqual({d["dest"] for d in acts["img-wai"]["params"]["downloads"]}, EXPECTED["wai"])

    def test_remote_comfy_downloads_nothing_here(self):
        probe = _probe("cuda")
        plan = setup_plan.build_plan(probe, _choices(probe, ["wai"], comfy="url"), CATALOG)
        a = self._img_actions(plan)["img-wai"]
        self.assertEqual(a["kind"], "noop")
        self.assertEqual(a["gb"], 0.0)
        self.assertIn("checkpoints/WAI-Nsfw-Illustrious-17.safetensors", a["detail"])


class FakeDownloader:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail or {}

    def __call__(self, url, dest, expected_sha256=None, token="", on_progress=None, catalog=None):
        self.calls.append({"url": url, "dest": dest, "sha": expected_sha256, "token": token})
        if url in self.fail:
            raise self.fail[url]
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(b"x" * int(url.rsplit("size=", 1)[1]))
        if on_progress:
            on_progress(1.0)
        return dest


def _dl(name, sub, size, auth=None):
    return {"url": f"https://huggingface.co/x/{name}?size={size}", "dest": f"{sub}/{name}", "bytes": size,
            "sha256": None, "auth": auth, "license": ""}


class TestStep(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.paths = setup_apply.default_paths(app_dir=self.td.name, config_dir=os.path.join(self.td.name, "cfg"),
                                               home=self.td.name)
        self.models = os.path.join(self.paths["comfy_shared"], "models")

    def tearDown(self):
        self.td.cleanup()

    def _job(self, params, downloader):
        plan = {"actions": [{"id": "img-x", "kind": "comfy_model_download", "what": "Download X", "detail": "",
                             "gb": 1.0, "params": params}]}
        return setup_apply.InstallJob(plan, _probe("cuda"), CATALOG, paths=self.paths, downloader=downloader)

    def _params(self, downloads, **kw):
        return {"id": "x", "name": "Model X", "downloads": downloads, "hf_token": "", "civitai_key": "",
                "license_accepted": True, "license_page": "https://huggingface.co/org/x", **kw}

    def test_downloads_every_file_and_skips_existing(self):
        dls = [_dl("big.safetensors", "diffusion_models", 300, auth="hf"), _dl("te.safetensors", "text_encoders", 200),
               _dl("ckpt.safetensors", "checkpoints", 250, auth="civitai")]
        os.makedirs(os.path.join(self.models, "text_encoders"))
        with open(os.path.join(self.models, "text_encoders", "te.safetensors"), "wb") as f:
            f.write(b"y" * 200)   # already there, right size
        os.makedirs(self.paths["config_dir"])
        with open(os.path.join(self.paths["config_dir"], "civitai-api-key"), "w") as f:
            f.write("civitai-key-from-settings\n")
        fake = FakeDownloader()
        job = self._job(self._params(dls, hf_token="hf_secret123"), fake)
        job._execute(0, job.items[0])
        got = {os.path.relpath(c["dest"], self.models): c["token"] for c in fake.calls}
        self.assertEqual(got, {"diffusion_models/big.safetensors": "hf_secret123",
                               "checkpoints/ckpt.safetensors": "civitai-key-from-settings"})
        for d in dls:
            self.assertEqual(os.path.getsize(os.path.join(self.models, d["dest"])), d["bytes"])
        with open(os.path.join(self.models, "text_encoders", "te.safetensors"), "rb") as f:
            self.assertEqual(f.read(1), b"y")   # kept, not fetched again
        self.assertEqual(job.items[0]["p"], 0.99)

        fake2 = FakeDownloader()   # a second run fetches nothing
        job2 = self._job(self._params(dls, hf_token="hf_secret123"), fake2)
        job2._execute(0, job2.items[0])
        self.assertEqual(fake2.calls, [])

    def test_wrong_size_file_is_replaced(self):
        dls = [_dl("vae.safetensors", "vae", 120)]
        os.makedirs(os.path.join(self.models, "vae"))
        with open(os.path.join(self.models, "vae", "vae.safetensors"), "wb") as f:
            f.write(b"short")
        fake = FakeDownloader()
        job = self._job(self._params(dls), fake)
        job._execute(0, job.items[0])
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(os.path.getsize(os.path.join(self.models, "vae", "vae.safetensors")), 120)

    def test_gated_file_without_token_fails_before_downloading(self):
        dls = [_dl("vae.safetensors", "vae", 100), _dl("big.safetensors", "diffusion_models", 300, auth="hf")]
        fake = FakeDownloader()
        job = self._job(self._params(dls, hf_token=""), fake)
        job.start()
        job._thread.join(5)
        snap = job.snapshot()
        self.assertEqual(snap["items"][0]["state"], "fail")
        self.assertIn("no token", snap["items"][0]["errDetail"])
        self.assertIn("https://huggingface.co/org/x", snap["items"][0]["errDetail"])
        self.assertEqual(fake.calls, [])

    def test_gated_file_without_license_fails(self):
        job = self._job(self._params([_dl("big.safetensors", "diffusion_models", 300, auth="hf")],
                                     hf_token="hf_secret123", license_accepted=False), FakeDownloader())
        with self.assertRaisesRegex(RuntimeError, "license"):
            job._execute(0, job.items[0])

    def test_hf_refusal_says_what_to_do(self):
        d = _dl("big.safetensors", "diffusion_models", 300, auth="hf")
        err = urllib.error.HTTPError(d["url"], 403, "Forbidden", {}, None)
        job = self._job(self._params([d], hf_token="hf_secret123"), FakeDownloader(fail={d["url"]: err}))
        with self.assertRaisesRegex(RuntimeError, r"Accept the license at https://huggingface.co/org/x"):
            job._execute(0, job.items[0])

    def test_civitai_refusal_asks_for_key(self):
        d = _dl("ckpt.safetensors", "checkpoints", 300, auth="civitai")
        err = urllib.error.HTTPError(d["url"], 401, "Unauthorized", {}, None)
        job = self._job(self._params([d]), FakeDownloader(fail={d["url"]: err}))
        with self.assertRaisesRegex(RuntimeError, "Civitai API key"):
            job._execute(0, job.items[0])

    def test_bad_dest_is_refused(self):
        bad = _dl("evil.safetensors", "checkpoints", 10)
        bad["dest"] = "../../evil.safetensors"
        job = self._job(self._params([bad]), FakeDownloader())
        with self.assertRaises(RuntimeError):
            job._execute(0, job.items[0])
        self.assertEqual(setup_plan.comfy_downloads({"comfy_downloads": [bad]}), [])

    def test_link_adds_shared_folder_to_existing_yaml(self):
        cdir = os.path.join(self.td.name, "MyComfy")
        os.makedirs(cdir)
        yaml = os.path.join(cdir, "extra_model_paths.yaml")
        with open(yaml, "w") as f:
            f.write("mine:\n  base_path: /data/models")
        job = self._job(self._params([]), FakeDownloader())
        job._do_comfy_link(0, {"dir": cdir})
        job._do_comfy_link(0, {"dir": cdir})   # once only
        with open(yaml) as f:
            text = f.read()
        self.assertTrue(text.startswith("mine:\n  base_path: /data/models\nshiel:\n"))
        self.assertEqual(text.count("shiel:"), 1)
        self.assertIn(f"base_path: {self.models}", text)


if __name__ == "__main__":
    unittest.main()
