"""Image models: the registry, drop-in checkpoints, per-model settings, LoRA families, workflows, the MLX engine path.
Run:  venv/bin/python -m unittest discover tests"""
import io
import json
import os
import struct
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.image import imagegen  # noqa: E402
from shiel.image import imageskill  # noqa: E402
from shiel.image.imagegen import ImageError  # noqa: E402
from PIL import Image  # noqa: E402

A = "a@example.com"


def write_safetensors(path, keys):
    header = {k: {"dtype": "F16", "shape": [1], "data_offsets": [2 * i, 2 * i + 2]} for i, k in enumerate(keys)}
    hb = json.dumps(header).encode()
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", len(hb)) + hb + b"\0\0" * len(keys))


class Models(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = self.tmp.name
        self.dirs = {k: os.path.join(d, k) for k in ("checkpoints", "diffusion_models", "text_encoders", "vae", "mlx",
                                                     "loras", "gallery")}
        for p in self.dirs.values():
            os.makedirs(p)
        patches = [mock.patch.object(imagegen, "CKPT_DIR", self.dirs["checkpoints"]),
                   mock.patch.object(imagegen, "UNET_DIR", self.dirs["diffusion_models"]),
                   mock.patch.object(imagegen, "TE_DIR", self.dirs["text_encoders"]),
                   mock.patch.object(imagegen, "VAE_DIR", self.dirs["vae"]),
                   mock.patch.object(imagegen, "MLX_DIR", self.dirs["mlx"]),
                   mock.patch.object(imagegen, "LORA_DIR", self.dirs["loras"]),
                   mock.patch.object(imagegen, "GALLERY", self.dirs["gallery"]),
                   mock.patch.object(imagegen, "LORA_OWNERS", os.path.join(self.dirs["gallery"], "o.json")),
                   mock.patch.dict(imagegen.CFG, {"models": {}, "default_model": "wai-illustrious-17",
                                                    "drawthings": False}),   # not this Mac's Draw Things models
                   mock.patch.object(imagegen, "sampler_options",
                                     return_value=(imagegen.FALLBACK_SAMPLERS, imagegen.FALLBACK_SCHEDULERS))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        imagegen._models_cache["at"] = 0
        self.addCleanup(lambda: imagegen._models_cache.update(at=0))

    def install_wai(self):
        write_safetensors(os.path.join(self.dirs["checkpoints"], "WAI-Nsfw-Illustrious-17.safetensors"),
                          ["conditioner.embedders.1.model.x", "model.diffusion_model.y"])
        open(os.path.join(self.dirs["vae"], "sdxl-vae-fp16-fix.safetensors"), "wb").close()
        imagegen._models_cache["at"] = 0

    def install_flux(self):
        os.makedirs(os.path.join(self.dirs["mlx"], "flux2-klein-9b-8bit", "transformer"))
        imagegen._models_cache["at"] = 0

    def put_lora(self, name, base):
        open(os.path.join(self.dirs["loras"], name), "wb").close()
        with open(imagegen._lora_meta_path(name), "w") as f:
            json.dump({"title": name, "base_model": base}, f)
        imagegen.claim_lora(A, name)

    # -- registry
    def test_only_installed_models_listed(self):
        self.assertEqual(imagegen.models(), {})
        self.assertIsNone(imagegen.default_model_id())
        self.install_wai()
        self.assertEqual(list(imagegen.models()), ["wai-illustrious-17"])
        self.install_flux()
        self.assertEqual(list(imagegen.models()), ["wai-illustrious-17", "flux2-klein-9b"])
        self.assertEqual(imagegen.default_model_id(), "wai-illustrious-17")

    def test_dropin_checkpoints_detected_by_header(self):
        c = self.dirs["checkpoints"]
        write_safetensors(os.path.join(c, "PonyMix v2.safetensors"), ["conditioner.embedders.1.model.x"])
        write_safetensors(os.path.join(c, "dreamy15.safetensors"),
                          ["cond_stage_model.transformer.text_model.x", "model.diffusion_model.y"])
        write_safetensors(os.path.join(c, "some-flux.safetensors"), ["double_blocks.0.img_attn.qkv.weight"])
        with open(os.path.join(c, "broken.safetensors"), "wb") as f:
            f.write(b"not a safetensors file")
        open(os.path.join(self.dirs["vae"], "sdxl-vae-fp16-fix.safetensors"), "wb").close()
        ms = imagegen.models()
        self.assertEqual(sorted(ms), ["ckpt-dreamy15", "ckpt-ponymix-v2"])
        self.assertEqual(ms["ckpt-ponymix-v2"]["kind"], "sdxl")
        self.assertEqual(ms["ckpt-ponymix-v2"]["files"]["checkpoint"], "PonyMix v2.safetensors")
        self.assertEqual(ms["ckpt-dreamy15"]["kind"], "sd1")
        self.assertEqual(ms["ckpt-dreamy15"]["loras"], "sd1")
        pub = imagegen.public_model(ms["ckpt-ponymix-v2"])
        self.assertFalse(pub["quality_tags"])     # WAI's quality tags are WAI's
        self.assertTrue(pub["scheduler"])

    def test_sdxl_works_without_external_vae(self):
        """SDXL checkpoints have a baked-in VAE; missing sdxl-vae-fp16-fix.safetensors shouldn't hide them."""
        write_safetensors(os.path.join(self.dirs["checkpoints"], "MySDXL.safetensors"),
                          ["conditioner.embedders.1.model.x"])
        ms = imagegen.models()
        self.assertIn("ckpt-mysdxl", ms)
        p = imagegen.normalize({"model": "ckpt-mysdxl", "prompt": "a cat", "loras": []}, {}, A)
        g = imagegen.workflow(p, "x")
        self.assertNotIn("vae", g)
        self.assertEqual(g["decode"]["inputs"]["vae"], ["ckpt", 2])
        open(os.path.join(self.dirs["vae"], "sdxl-vae-fp16-fix.safetensors"), "wb").close()
        g2 = imagegen.workflow(p, "x")
        self.assertEqual(g2["vae"]["class_type"], "VAELoader")
        self.assertEqual(g2["decode"]["inputs"]["vae"], ["vae", 0])

    def test_flux2_comfy_safetensors_auto_detected(self):
        """FLUX.2 klein 9B switches to ComfyUI automatically when its ComfyUI safetensors are present."""
        for d, fn in (("diffusion_models", "flux-2-klein-9b-fp8.safetensors"),
                      ("text_encoders", "qwen_3_8b_fp8mixed.safetensors"),
                      ("vae", "flux2-vae.safetensors")):
            open(os.path.join(self.dirs[d], fn), "wb").close()
        imagegen._models_cache["at"] = 0
        m = imagegen.models()["flux2-klein-9b"]
        self.assertEqual(m["engine"], "comfy")
        p = imagegen.normalize({"model": "flux2-klein-9b", "prompt": "a red fox", "loras": []}, {}, A)
        g = imagegen.workflow(p, "x")
        self.assertEqual(g["unet"]["inputs"]["unet_name"], "flux-2-klein-9b-fp8.safetensors")
        self.assertEqual(g["clip"]["inputs"]["type"], "flux2")

    def test_warm_defaults_off_without_drawthings_on_comfy(self):
        self.install_wai()
        svc = imagegen.Service.__new__(imagegen.Service)
        svc.jobs, svc.current, svc.loaded, svc.loaded_model, svc.last_activity = [], None, False, None, 0
        svc.cond = imagegen.threading.Condition()
        with mock.patch.object(imagegen, "dt_cli", return_value=None), \
                mock.patch.object(imagegen.threading, "Thread") as th:
            with mock.patch.dict(imagegen.CFG, {"warm": None}):
                self.assertFalse(svc.warm("wai-illustrious-17"))
                th.assert_not_called()
            with mock.patch.dict(imagegen.CFG, {"warm": True}):
                self.assertTrue(svc.warm("wai-illustrious-17"))
                th.assert_called_once()

    def test_config_adds_and_overrides_models(self):
        self.install_wai()
        with mock.patch.dict(imagegen.CFG, {"models": {
                "wai-illustrious-17": {"defaults": {"steps": 24}},
                "my-flux": {"kind": "flux2", "name": "My FLUX", "files": {"unet": "u.safetensors", "clip": "c.safetensors",
                                                                          "vae": "v.safetensors"},
                            "defaults": dict(imagegen.BUILTIN_MODELS["flux2-klein-9b"]["defaults"]),
                            "sizes": imagegen.FLUX2_SIZES, "loras": "flux2-klein-9b"}}}):
            imagegen._models_cache["at"] = 0
            ms = imagegen.models()
            self.assertEqual(ms["wai-illustrious-17"]["defaults"]["steps"], 24)
            self.assertEqual(ms["wai-illustrious-17"]["defaults"]["cfg"], 6.0)   # merged, not replaced
            self.assertNotIn("my-flux", ms)                                     # files missing
            for d, n in (("diffusion_models", "u"), ("text_encoders", "c"), ("vae", "v")):
                open(os.path.join(self.dirs[d], n + ".safetensors"), "wb").close()
            imagegen._models_cache["at"] = 0
            self.assertIn("my-flux", imagegen.models())

    # -- settings per model
    def test_legacy_settings_belong_to_wai(self):
        self.install_wai()
        self.install_flux()
        img = {"width": 1024, "height": 1536, "steps": 22}
        self.assertEqual(imagegen.settings_model(img), "wai-illustrious-17")
        cur = imagegen.model_settings(img)
        self.assertEqual((cur["width"], cur["height"], cur["steps"], cur["cfg"]), (1024, 1536, 22, 6.0))
        flux = imagegen.model_settings(img, "flux2-klein-9b")
        self.assertEqual((flux["width"], flux["steps"], flux["cfg"]), (1024, 4, 1.0))

    def test_switch_model_keeps_each_models_values(self):
        self.install_wai()
        self.install_flux()
        img = {"width": 1088, "height": 1472, "steps": 20, "loras": [{"name": "x.safetensors", "weight": 1}],
               "prompt": "kept", "sfw": False}
        img = imagegen.switch_model(img, "flux2-klein-9b")
        self.assertEqual((img["model"], img["steps"], img["width"], img["loras"]), ("flux2-klein-9b", 4, 1024, []))
        self.assertEqual((img["prompt"], img["sfw"]), ("kept", False))               # not per model
        self.assertEqual(img["per_model"]["wai-illustrious-17"]["steps"], 20)
        img["steps"] = 6
        img = imagegen.switch_model(img, "wai-illustrious-17")
        self.assertEqual((img["steps"], img["height"], img["loras"][0]["name"]), (20, 1472, "x.safetensors"))
        self.assertEqual(img["per_model"]["flux2-klein-9b"]["steps"], 6)
        self.assertNotIn("wai-illustrious-17", img["per_model"])
        with self.assertRaises(ImageError):
            imagegen.switch_model(img, "nope")

    def test_sized_uses_model_presets(self):
        self.install_wai()
        self.install_flux()
        flux, wai = imagegen.get_model("flux2-klein-9b"), imagegen.get_model("wai-illustrious-17")
        self.assertEqual(imagegen.sized(flux, 1024, 1024, "portrait"), (896, 1152))
        self.assertEqual(imagegen.sized(flux, 1152, 896, "square"), (1024, 1024))
        self.assertEqual(imagegen.sized(wai, 1280, 1280, "landscape"), (1472, 1088))
        self.assertEqual(imagegen.sized(wai, 1088, 1472, "square"), (1280, 1280))

    # -- normalize / LoRA families
    def test_normalize_applies_model_limits_and_families(self):
        self.install_wai()
        self.install_flux()
        self.put_lora("sdxl-style.safetensors", "Illustrious")
        self.put_lora("klein-style.safetensors", "Flux.2 Klein 9B")
        self.put_lora("old.safetensors", "")                       # no Civitai metadata: SDXL
        fams = {l["name"]: l["family"] for l in imagegen.list_loras(A)}
        self.assertEqual(fams, {"klein-style.safetensors": "flux2-klein-9b", "old.safetensors": "sdxl",
                                "sdxl-style.safetensors": "sdxl"})
        p = imagegen.normalize({"prompt": "a fox", "model": "flux2-klein-9b", "steps": 40, "cfg": 9,
                                "scheduler": "karras", "quality_tags": True,
                                "loras": [{"name": "klein-style", "weight": 0.8}]}, {}, A)
        self.assertEqual((p["model"], p["steps"], p["cfg"], p["scheduler"], p["quality_tags"]),
                         ("flux2-klein-9b", 12, 5.0, "flux2", False))
        with self.assertRaisesRegex(ImageError, "is for SDXL"):
            imagegen.normalize({"prompt": "a", "model": "flux2-klein-9b", "loras": [{"name": "sdxl-style"}]}, {}, A)
        with self.assertRaisesRegex(ImageError, "FLUX.2 klein 9B"):
            imagegen.normalize({"prompt": "a", "loras": [{"name": "klein-style"}]}, {}, A)   # WAI by default
        with self.assertRaisesRegex(ImageError, "isn't installed"):
            imagegen.normalize({"prompt": "a", "model": "ckpt-gone"}, {}, A)
        # the account's flux settings (per_model) fill in what the request leaves out
        base = {"model": "wai-illustrious-17", "per_model": {"flux2-klein-9b": {"steps": 6, "width": 896, "height": 1152}}}
        p = imagegen.normalize({"prompt": "a", "model": "flux2-klein-9b"}, base, A)
        self.assertEqual((p["steps"], p["width"], p["height"]), (6, 896, 1152))
        self.assertEqual(imagegen.compatible_loras([{"name": "sdxl-style.safetensors"}, {"name": "klein-style.safetensors"}],
                                                   "flux2-klein-9b", A), [{"name": "klein-style.safetensors"}])

    def test_lora_family_of_civitai_bases(self):
        f = imagegen.lora_family
        self.assertEqual([f("Illustrious"), f("Pony"), f("SDXL 1.0"), f("NoobAI"), f("SD 1.5"),
                          f("Flux.2 Klein 9B"), f("Flux.2 Klein 9B-base"), f("Flux.1 D"), f("Flux.2 Klein 4B"), f("")],
                         ["sdxl", "sdxl", "sdxl", "sdxl", "sd1", "flux2-klein-9b", "flux2-klein-9b", None, None, "sdxl"])

    # -- workflows
    def test_ckpt_and_comfy_flux2_workflows(self):
        self.install_wai()
        p = imagegen.normalize({"prompt": "1girl", "loras": []}, {}, A)
        g = imagegen.workflow(p, "x")
        self.assertEqual(g["ckpt"]["inputs"]["ckpt_name"], "WAI-Nsfw-Illustrious-17.safetensors")
        self.assertEqual(g["sampler"]["class_type"], "KSampler")
        self.assertIn("nsfw", g["neg"]["inputs"]["text"])
        fluxdef = {"kind": "flux2", "name": "F", "version": "", "files": {"unet": "u", "clip": "c", "vae": "v"},
                   "defaults": dict(imagegen.BUILTIN_MODELS["flux2-klein-9b"]["defaults"]), "prompt": "natural",
                   "loras": "flux2-klein-9b", "sizes": imagegen.FLUX2_SIZES, "id": "f"}
        with mock.patch.object(imagegen, "get_model", side_effect=lambda mid: fluxdef if mid == "f" else None):
            pf = {"model": "f", "prompt": "a fox", "negative": "blurry", "width": 1024, "height": 768, "steps": 4,
                  "cfg": 1.0, "sampler": "euler", "scheduler": "flux2", "seed": 5, "quality_tags": False, "sfw": True,
                  "loras": [{"name": "k.safetensors", "weight": 0.7}]}
            g = imagegen.workflow(pf, "x")
            self.assertEqual(g["clip"]["inputs"]["type"], "flux2")
            self.assertEqual(g["neg"]["class_type"], "ConditioningZeroOut")      # CFG 1: no negative pass
            self.assertEqual(g["sigmas"]["inputs"], {"steps": 4, "width": 1024, "height": 768})
            self.assertEqual(g["lora0"]["class_type"], "LoraLoaderModelOnly")
            self.assertEqual(g["guider"]["inputs"]["model"], ["lora0", 0])
            self.assertEqual(imagegen.final_prompts(pf)[1], "blurry")             # no "nsfw" tag for prose models
            g = imagegen.workflow(dict(pf, cfg=3.0), "x")
            self.assertEqual(g["neg"]["class_type"], "CLIPTextEncode")
            self.assertNotIn("Negative prompt", imagegen.a1111_parameters(pf))


class FakeMlx(BaseHTTPRequestHandler):
    events = []
    seen = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        FakeMlx.seen.append((self.path, body))
        if self.path != "/generate":
            out = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        self.send_response(200)
        self.end_headers()
        for ev in FakeMlx.events:
            self.wfile.write((json.dumps(ev) + "\n").encode())
            self.wfile.flush()


class MlxRender(unittest.TestCase):
    def setUp(self):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeMlx)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        buf = io.BytesIO()
        Image.new("RGB", (64, 48), "red").save(buf, "PNG")
        import base64
        self.png = base64.b64encode(buf.getvalue()).decode()
        model = dict(imagegen.BUILTIN_MODELS["flux2-klein-9b"], id="flux2-klein-9b")
        patches = [mock.patch.dict(imagegen.CFG, {"mlx": f"http://127.0.0.1:{self.srv.server_port}",
                                                  "drawthings": False}),   # not this Mac's Draw Things models
                   mock.patch.object(imagegen, "GALLERY", self.tmp.name),
                   mock.patch.object(imagegen, "get_model", side_effect=lambda mid: model if mid == model["id"] else None)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.svc = imagegen.Service.__new__(imagegen.Service)
        self.svc.cond, self.svc.version, self.svc.jobs = threading.Condition(), 0, []
        self.svc.loaded, self.svc.loaded_model, self.svc.step_s = False, None, {}
        FakeMlx.seen = []

    def job(self):
        p = {"model": "flux2-klein-9b", "prompt": "a fox", "negative": "", "width": 1024, "height": 1024, "steps": 4,
             "cfg": 1.0, "sampler": "euler", "scheduler": "flux2", "seed": 7, "quality_tags": False, "sfw": True,
             "loras": [{"name": "k.safetensors", "weight": 0.5}]}
        return imagegen.RenderJob(A, p, "image")

    def test_stream_to_gallery(self):
        FakeMlx.events = [{"event": "phase", "phase": "loading"}, {"event": "phase", "phase": "sampling"}] + [
            e for i in range(1, 5) for e in ({"event": "progress", "step": i, "steps": 4},
                                             {"event": "preview", "jpeg": "AAAA"})] + [
            {"event": "phase", "phase": "decoding"}, {"event": "done", "png": self.png, "seconds": 3}]
        j = self.job()
        self.svc._render(j)
        path, body = FakeMlx.seen[-1]
        self.assertEqual(path, "/generate")
        self.assertEqual((body["guidance"], body["seed"], body["loras"]), (1.0, 7, [{"name": "k.safetensors", "scale": 0.5}]))
        self.assertEqual((j.step, j.preview_n, j.image["w"]), (4, 4, 64))
        self.assertEqual(self.svc.loaded_model, "flux2-klein-9b")
        self.assertIn("flux2-klein-9b", self.svc.step_s)
        meta = imagegen.image_meta(A, j.image["id"])
        self.assertEqual((meta["model"], meta["model_name"]), ("flux2-klein-9b", "FLUX.2 klein 9B"))

    def test_engine_error_and_cancel(self):
        FakeMlx.events = [{"event": "error", "message": "boom"}]
        with self.assertRaisesRegex(ImageError, "boom"):
            self.svc._render(self.job())
        FakeMlx.events = [{"event": "progress", "step": 1, "steps": 4}, {"event": "cancelled"}]
        j = self.job()
        self.svc._render(j)
        self.assertTrue(j.cancelled)
        self.assertIsNone(j.image)
        imagegen._drop_prompt(imagegen.MLX_JOB)
        self.assertEqual(FakeMlx.seen[-1][0], "/cancel")

    def test_switching_engines_frees_the_other(self):
        FakeMlx.events = [{"event": "done", "png": self.png, "seconds": 1}]
        self.svc.loaded_model = "wai-illustrious-17"
        with mock.patch.object(imagegen, "comfy") as comfy:
            with mock.patch.object(imagegen, "get_model", side_effect=lambda mid: {
                    "flux2-klein-9b": dict(imagegen.BUILTIN_MODELS["flux2-klein-9b"], id="flux2-klein-9b"),
                    "wai-illustrious-17": dict(imagegen.BUILTIN_MODELS["wai-illustrious-17"], id="wai-illustrious-17")
            }.get(mid)):
                self.svc._render(self.job())
        comfy.assert_any_call("POST", "/free", {"unload_models": True, "free_memory": True}, timeout=10)
        self.assertEqual(self.svc.loaded_model, "flux2-klein-9b")


class SkillWithModels(unittest.TestCase):
    """The chat tools follow the account's model: plain-language prompts for FLUX.2, model switching."""
    def setUp(self):
        models = {k: dict(v, id=k) for k, v in imagegen.BUILTIN_MODELS.items()}
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.makedirs(os.path.join(self.tmp.name, "loras"))
        patches = [mock.patch.object(imagegen, "models", return_value=models),
                   mock.patch.object(imagegen, "LORA_DIR", os.path.join(self.tmp.name, "loras")),
                   mock.patch.object(imagegen, "GALLERY", self.tmp.name),
                   mock.patch.object(imagegen, "LORA_OWNERS", os.path.join(self.tmp.name, "o.json")),
                   mock.patch.object(imagegen, "sampler_options",
                                     return_value=(imagegen.FALLBACK_SAMPLERS, imagegen.FALLBACK_SCHEDULERS)),
                   mock.patch.object(imagegen, "free_gb", return_value=100)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        svc = imagegen.Service.__new__(imagegen.Service)
        svc.cond, svc.version, svc.jobs = threading.Condition(), 0, []
        svc.loaded, svc.loaded_model, svc.step_s = False, None, {}
        svc.downloads = imagegen.Downloads(svc)
        p = mock.patch.object(imagegen, "SERVICE", svc)
        p.start()
        self.addCleanup(p.stop)
        self.svc = svc
        self.saved = []

    def run_tool(self, name, args, settings):
        return imageskill.run_tool(name, args, A, settings, put_settings=self.saved.append,
                                   llm=lambda m, n: self.fail("no tag writing for FLUX.2"))

    def test_queue_uses_description_as_prompt_for_flux(self):
        settings = {"image": {"model": "flux2-klein-9b"}}
        text, ui = self.run_tool("queue_images", {"tasks": [{"description": "a fox in the snow", "orientation": "portrait"}]},
                                 settings)
        self.assertTrue(ui["ok"], text)
        p = self.svc.jobs[0].params
        self.assertEqual((p["model"], p["prompt"], p["width"], p["height"], p["steps"]),
                         ("flux2-klein-9b", "a fox in the snow", 896, 1152, 4))
        self.assertIn("plain-English", imageskill.system_prompt(settings))
        self.assertIn("Danbooru", imageskill.system_prompt({}))
        tools = imagegen.tools_for(False, A, settings)
        self.assertIn("plain English", tools[0]["function"]["description"])

    def test_settings_switch_model(self):
        text, ui = self.run_tool("image_settings", {"set": {"model": "FLUX.2 klein", "steps": 30}},
                                 {"image": {"steps": 20, "prompt": "p"}})
        self.assertTrue(ui["ok"], text)
        img = self.saved[-1]["image"]
        self.assertEqual((img["model"], img["steps"], img["prompt"]), ("flux2-klein-9b", 12, "p"))   # capped at 12
        self.assertEqual(img["per_model"]["wai-illustrious-17"]["steps"], 20)
        text, ui = self.run_tool("image_settings", {}, {"image": img})
        d = json.loads(text)
        self.assertEqual((d["model"], d["prompt_style"]), ("flux2-klein-9b", "plain sentences"))
        self.assertNotIn("schedulers", d)
        text, ui = self.run_tool("image_settings", {"set": {"model": "sdxl-thing"}}, {"image": img})
        self.assertFalse(ui["ok"])
        self.assertIn("Installed:", text)


if __name__ == "__main__":
    unittest.main()
