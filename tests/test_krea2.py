"""Krea 2 Turbo (MLX engine).
Run:  venv/bin/python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.image import imagegen  # noqa: E402
from shiel.image import imageskill  # noqa: E402
from shiel.image.imagegen import ImageError  # noqa: E402

A = "a@example.com"


class Krea2Model(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.mlx = os.path.join(self.tmp.name, "mlx")
        self.loras = os.path.join(self.tmp.name, "loras")
        self.unet = os.path.join(self.tmp.name, "diffusion_models")
        self.te = os.path.join(self.tmp.name, "text_encoders")
        self.vae = os.path.join(self.tmp.name, "vae")
        empty = os.path.join(self.tmp.name, "empty")
        for d in (self.mlx, self.loras, self.unet, self.te, self.vae, empty):
            os.makedirs(d)
        patches = [mock.patch.object(imagegen, "MLX_DIR", self.mlx),
                   mock.patch.object(imagegen, "CKPT_DIR", empty),
                   mock.patch.object(imagegen, "UNET_DIR", self.unet),
                   mock.patch.object(imagegen, "TE_DIR", self.te),
                   mock.patch.object(imagegen, "VAE_DIR", self.vae),
                   mock.patch.object(imagegen, "LORA_DIR", self.loras),
                   mock.patch.object(imagegen, "GALLERY", self.tmp.name),
                   mock.patch.object(imagegen, "LORA_OWNERS", os.path.join(self.tmp.name, "o.json")),
                   mock.patch.dict(imagegen.CFG, {"models": {}, "default_model": "wai-illustrious-17",
                                                    "drawthings": False}),   # not this Mac's Draw Things models
                   mock.patch.object(imagegen, "sampler_options",
                                     return_value=(imagegen.FALLBACK_SAMPLERS, imagegen.FALLBACK_SCHEDULERS))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        imagegen._models_cache["at"] = 0
        self.addCleanup(lambda: imagegen._models_cache.update(at=0))

    def install_krea(self):
        d = os.path.join(self.mlx, "krea2-turbo-q4")
        os.makedirs(d)
        with open(os.path.join(d, "model.safetensors.index.json"), "w") as f:
            json.dump({"weight_map": {}}, f)
        imagegen._models_cache["at"] = 0

    def test_listed_once_the_mflux_save_is_there(self):
        self.assertNotIn("krea2-turbo", imagegen.models())
        os.makedirs(os.path.join(self.mlx, "krea2-turbo-q4"))           # an empty folder is not a model
        imagegen._models_cache["at"] = 0
        self.assertNotIn("krea2-turbo", imagegen.models())
        os.rmdir(os.path.join(self.mlx, "krea2-turbo-q4"))
        self.install_krea()
        m = imagegen.models()["krea2-turbo"]
        self.assertEqual((m["kind"], m["engine"], m["loras"]), ("krea2", "mlx", "krea2"))
        pub = imagegen.public_model(m)
        self.assertFalse(pub["scheduler"])
        self.assertFalse(pub["sfw_filter"])
        self.assertTrue(pub["negative_needs_cfg"])
        self.assertEqual(pub["samplers"], ["er_sde", "euler"])
        self.assertEqual(imagegen._mlx_target("krea2-turbo"), {"arch": "krea2", "model": "krea2-turbo-q4"})

    def test_normalize_defaults_and_sampler(self):
        self.install_krea()
        p = imagegen.normalize({"prompt": "a woman reading in a cafe", "model": "krea2-turbo"}, {}, A)
        self.assertEqual((p["steps"], p["cfg"], p["sampler"], p["scheduler"]), (8, 1.0, "er_sde", "krea2"))
        self.assertEqual((p["width"], p["height"]), (1024, 1024))
        p = imagegen.normalize({"prompt": "x", "model": "krea2-turbo", "sampler": "euler"}, {}, A)
        self.assertEqual(p["sampler"], "euler")
        p = imagegen.normalize({"prompt": "x", "model": "krea2-turbo", "sampler": "dpmpp_2m", "steps": 40}, {}, A)
        self.assertEqual((p["sampler"], p["steps"]), ("er_sde", 16))    # not a Krea sampler; steps capped
        self.assertNotIn("Negative prompt", imagegen.a1111_parameters(dict(p, negative="blurry")))
        self.assertIn("Model: Krea 2 Turbo", imagegen.a1111_parameters(p))
        with self.assertRaises(ImageError):
            imagegen.workflow(p, "x")                                    # not a ComfyUI model

    def test_lora_family(self):
        self.assertEqual(imagegen.lora_family("Krea 2"), "krea2")
        self.assertEqual(imagegen.lora_family("Flux.2 Klein 9B"), "flux2-klein-9b")
        self.assertIsNone(imagegen.lora_family("Flux.1 Krea"))
        self.install_krea()
        name = "nsfw-krea.safetensors"
        open(os.path.join(self.loras, name), "wb").close()
        with open(imagegen._lora_meta_path(name), "w") as f:
            json.dump({"title": "x", "base_model": "Krea 2"}, f)
        imagegen.claim_lora(A, name)
        p = imagegen.normalize({"prompt": "x", "model": "krea2-turbo", "loras": [{"name": name, "weight": 0.8}]}, {}, A)
        self.assertEqual(p["loras"], [{"name": name, "weight": 0.8}])

    def test_skill_settings_offer_krea_samplers(self):
        self.install_krea()
        text, ui = imageskill._image_settings(A, {}, {"image": {"model": "krea2-turbo"}}, None)
        out = json.loads(text)
        self.assertEqual(out["samplers"], ["er_sde", "euler"])
        self.assertNotIn("schedulers", out)
        self.assertEqual(out["prompt_style"], "plain sentences")

    def test_comfy_safetensors_auto_detected_and_workflow(self):
        """Dropping Krea 2 Turbo safetensors into the ComfyUI folders enables it on ComfyUI with no config."""
        for d, fn in ((self.unet, "krea2_turbo_fp8_scaled.safetensors"),
                      (self.te, "qwen3vl_4b_fp8_scaled.safetensors"),
                      (self.vae, "qwen_image_vae.safetensors")):
            open(os.path.join(d, fn), "wb").close()
        imagegen._models_cache["at"] = 0
        m = imagegen.models()["krea2-turbo"]
        self.assertEqual((m["kind"], m["engine"], m["loras"]), ("krea2", "comfy", "krea2"))
        name = "krea2_darkbrush.safetensors"
        open(os.path.join(self.loras, name), "wb").close()
        with open(imagegen._lora_meta_path(name), "w") as f:
            json.dump({"title": "x", "base_model": "Krea 2"}, f)
        imagegen.claim_lora(A, name)
        p = imagegen.normalize({"prompt": "a lantern in the rain", "model": "krea2-turbo",
                                "loras": [{"name": name, "weight": 0.8}]}, {}, A)
        g = imagegen.workflow(p, "x")
        self.assertEqual(g["unet"]["inputs"]["unet_name"], "krea2_turbo_fp8_scaled.safetensors")
        self.assertEqual(g["clip"]["inputs"], {"clip_name": "qwen3vl_4b_fp8_scaled.safetensors",
                                               "type": "krea2", "device": "default"})
        self.assertEqual(g["vae"]["inputs"]["vae_name"], "qwen_image_vae.safetensors")
        self.assertEqual(g["lora0"]["class_type"], "LoraLoaderModelOnly")
        self.assertEqual(g["lora0"]["inputs"]["lora_name"], name)
        self.assertEqual(g["neg"]["class_type"], "ConditioningZeroOut")
        self.assertEqual(g["sampler"]["class_type"], "KSampler")
        self.assertEqual(g["sampler"]["inputs"]["model"], ["lora0", 0])
        self.assertEqual(g["sampler"]["inputs"]["scheduler"], "simple")
        self.assertEqual(g["sampler"]["inputs"]["sampler_name"], "er_sde")
        g_cfg = imagegen.workflow(dict(p, cfg=2.5, negative="blurry"), "x")
        self.assertEqual(g_cfg["neg"]["class_type"], "CLIPTextEncode")
        self.assertEqual(g_cfg["neg"]["inputs"]["text"], "blurry")

    def test_comfy_custom_quant_override_without_engine_key(self):
        """Overriding only filenames in imagegen.json still switches Krea 2 to ComfyUI when MLX isn't installed."""
        for d, fn in ((self.unet, "krea2_turbo_bf16.safetensors"),
                      (self.te, "qwen3vl_4b_bf16.safetensors"),
                      (self.vae, "qwen_image_vae.safetensors")):
            open(os.path.join(d, fn), "wb").close()
        with mock.patch.dict(imagegen.CFG, {"models": {"krea2-turbo": {"files": {
                "unet": "krea2_turbo_bf16.safetensors", "clip": "qwen3vl_4b_bf16.safetensors"}}}}):
            imagegen._models_cache["at"] = 0
            m = imagegen.models()["krea2-turbo"]
            self.assertEqual(m["engine"], "comfy")
            self.assertEqual(m["files"]["unet"], "krea2_turbo_bf16.safetensors")


if __name__ == "__main__":
    unittest.main()
