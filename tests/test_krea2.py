"""Krea 2 Turbo (MLX engine) and its prompt guard against sexual content involving minors.
Run:  venv/bin/python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import imagegen  # noqa: E402
import imageskill  # noqa: E402
from imagegen import ImageError  # noqa: E402

A = "a@example.com"


class Krea2Model(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.mlx = os.path.join(self.tmp.name, "mlx")
        self.loras = os.path.join(self.tmp.name, "loras")
        os.makedirs(self.mlx)
        os.makedirs(self.loras)
        empty = os.path.join(self.tmp.name, "empty")
        os.makedirs(empty)
        patches = [mock.patch.object(imagegen, "MLX_DIR", self.mlx),
                   mock.patch.object(imagegen, "CKPT_DIR", empty),
                   mock.patch.object(imagegen, "LORA_DIR", self.loras),
                   mock.patch.object(imagegen, "GALLERY", self.tmp.name),
                   mock.patch.object(imagegen, "LORA_OWNERS", os.path.join(self.tmp.name, "o.json")),
                   mock.patch.dict(imagegen.CFG, {"models": {}, "default_model": "wai-illustrious-17"}),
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


class PromptGuard(unittest.TestCase):
    REFUSED = ["1girl, loli, nude", "teen, sexy lingerie", "17yo, naked", "school_girl uniform, nsfw",
               "a 12-year-old, nude", "young girl in lingerie", "Child, explicit sex", "shota, erotic",
               "aged-down character, topless", "middle schooler in panties"]
    ALLOWED = ["a nude woman on a beach", "a child playing in a park", "a mother and her kids at the beach",
               "18 year old woman nude", "woman, nsfw, breasts", "a 16 year-old boy, shirtless, soccer",
               "a teenage boy riding a skateboard", "two adults having sex, photorealistic"]

    def test_refusals(self):
        for t in self.REFUSED:
            self.assertTrue(imagegen.prompt_refusal(t), t)
        for t in self.ALLOWED:
            self.assertIsNone(imagegen.prompt_refusal(t), t)

    def test_normalize_refuses_for_krea_only(self):
        models = {k: dict(v, id=k) for k, v in imagegen.BUILTIN_MODELS.items()}
        with mock.patch.object(imagegen, "get_model", side_effect=models.get), \
                mock.patch.object(imagegen, "sampler_options",
                                  return_value=(imagegen.FALLBACK_SAMPLERS, imagegen.FALLBACK_SCHEDULERS)):
            with self.assertRaisesRegex(ImageError, "minor"):
                imagegen.normalize({"prompt": "loli, nude", "model": "krea2-turbo", "loras": []}, {}, A)
            # the negative prompt may name what to avoid
            p = imagegen.normalize({"prompt": "a woman, nude", "negative": "child, loli", "model": "krea2-turbo",
                                    "loras": []}, {}, A)
            self.assertEqual(p["negative"], "child, loli")
            # the other models are as they were (the user's choice)
            imagegen.normalize({"prompt": "loli, nude", "model": "wai-illustrious-17", "loras": []}, {}, A)

if __name__ == "__main__":
    unittest.main()
