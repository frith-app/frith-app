"""The chat model's image skill: Danbooru prompts, the queue, image settings.  Run:  venv/bin/python -m unittest discover tests"""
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

A, B = "a@example.com", "b@example.com"

# what Danbooru answers in these tests
TAGS = {"1girl": (0, 9), "solo": (0, 9), "long_hair": (0, 9), "silver_hair": (0, 9), "smile": (0, 9),
        "hatsune_miku": (4, 9), "vocaloid": (3, 9), "kimono": (0, 9), "red_kimono": (0, 9), "highres": (5, 9),
        "blonde_hair": (0, 9), "artoria_pendragon_(fate)": (4, 9), "smiling": (0, 0), "frieren": (4, 9)}
ALIASES = {"smiling": "smile", "blonde": "blonde_hair"}
AUTOCOMPLETE = {"silvr hair": [{"value": "silver_hair", "post_count": 500, "category": 0}],
                "glowing aura thing": [{"value": "aura", "post_count": 500, "category": 0}],
                "excalibur": [{"value": "excalibur_(fate/prototype)", "post_count": 30, "category": 0},
                              {"value": "excalibur_(fate/stay_night)", "post_count": 900, "category": 0}]}


def fake_get(path, params, timeout=8):
    if path == "tags.json":
        names = params["search[name_comma]"].split(",")
        return [{"name": n, "category": TAGS[n][0], "post_count": TAGS[n][1]} for n in names if n in TAGS]
    if path == "tag_aliases.json":
        names = params["search[antecedent_name_comma]"].split(",")
        return [{"antecedent_name": n, "consequent_name": ALIASES[n]} for n in names if n in ALIASES]
    if path == "autocomplete.json":
        return AUTOCOMPLETE.get(params["search[query]"], [])
    raise AssertionError(path)


class Tags(unittest.TestCase):
    def setUp(self):
        imageskill._cache.clear()
        imageskill._alias.clear()
        p = mock.patch.object(imageskill, "_get", side_effect=fake_get)
        self.get = p.start()
        self.addCleanup(p.stop)

    def test_split_tags_normalizes(self):
        self.assertEqual(imageskill.split_tags("Long Hair, (blue eyes:1.2), hatsune miku \\(cosplay\\), long hair,\n- solo"),
                         ["long_hair", "blue_eyes", "hatsune_miku_(cosplay)", "solo"])
        self.assertEqual(imageskill.split_tags("1girl, 2) red hair"), ["1girl", "red_hair"])

    def test_tag_text(self):
        self.assertEqual(imageskill.tag_text("artoria_pendragon_(fate)"), "artoria pendragon \\(fate\\)")
        self.assertEqual(imageskill.tag_text("^_^"), "^_^")

    def test_check_orders_and_corrects(self):
        tags, changes, unknown, checked = imageskill.check_tags(
            ["smiling", "highres", "long_hair", "vocaloid", "hatsune_miku", "solo", "1girl", "silvr_hair",
             "blonde", "glowing_aura_thing", "made_up_tag"])
        self.assertTrue(checked)
        self.assertEqual(tags[:4], ["solo", "1girl", "hatsune_miku", "vocaloid"])
        self.assertEqual(tags[-1], "highres")
        self.assertIn("smile", tags)
        self.assertIn("silver_hair", tags)
        self.assertIn("blonde_hair", tags)
        self.assertIn({"from": "smiling", "to": "smile"}, changes)
        self.assertIn({"from": "silvr_hair", "to": "silver_hair"}, changes)
        # 'aura' is too far from what was written: kept as written, flagged
        self.assertIn("glowing_aura_thing", tags)
        self.assertEqual(unknown, ["glowing_aura_thing", "made_up_tag"])

    def test_check_qualifiers(self):
        tags, changes, unknown, _ = imageskill.check_tags(["frieren_(frieren)", "excalibur", "1girl"])
        self.assertEqual(tags, ["1girl", "frieren", "excalibur_(fate/stay_night)"])
        self.assertEqual(unknown, [])
        self.assertEqual(len(changes), 2)

    def test_kept_tags_take_only_exact_fixes(self):
        tags, changes, unknown, _ = imageskill.check_tags(["silvr_hair", "frieren_(frieren)", "mytrigger", "smiling"],
                                                          keep=["silvr_hair", "frieren_(frieren)", "mytrigger", "smiling"])
        self.assertEqual(tags, ["frieren", "silvr_hair", "mytrigger", "smile"])
        self.assertEqual(unknown, [])

    def test_check_offline_keeps_tags(self):
        self.get.side_effect = OSError("offline")
        tags, changes, unknown, checked = imageskill.check_tags(["b", "a"])
        self.assertEqual((tags, checked), (["b", "a"], False))

    def test_tagify(self):
        seen = {}

        def llm(msgs, n):
            seen["msgs"] = msgs
            return "<think>x</think>Tags: masterpiece, 1girl, silver hair, Long_Hair, red kimono, smiling"
        r = imageskill.tagify("a girl in a red kimono", llm, keep=["my_trigger"], sfw=True)
        self.assertEqual(r["prompt"], "1girl, silver hair, long hair, red kimono, smile, my trigger")
        self.assertIn("safe for work", seen["msgs"][0]["content"])
        self.assertIn("my_trigger", seen["msgs"][-1]["content"])
        self.assertEqual(r["unknown"], [])
        r = imageskill.tagify("x", lambda m, n: "1girl", sfw=False, check=False)
        self.assertEqual((r["prompt"], r["checked"]), ("1girl", False))

    def test_danbooru_prompt_tool(self):
        text, ui = imageskill.run_tool("danbooru_prompt", {"description": "miku"}, A, {},
                                       llm=lambda m, n: "1girl, hatsune miku, nonsense_tag")
        self.assertTrue(ui["ok"])
        self.assertEqual(ui["prompt"], "1girl, hatsune miku, nonsense tag")
        self.assertIn("Not Danbooru tags", text)
        self.assertEqual(ui["unknown"], ["nonsense_tag"])


def fake_models():
    """Both built-in models, as if their files were installed."""
    return {k: dict(v, id=k) for k, v in imagegen.BUILTIN_MODELS.items()}


class WithLoras(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.loras = os.path.join(self.tmp.name, "loras")
        self.gallery = os.path.join(self.tmp.name, "gallery")
        os.makedirs(self.loras)
        os.makedirs(self.gallery)
        patches = [mock.patch.object(imagegen, "LORA_DIR", self.loras),
                   mock.patch.object(imagegen, "GALLERY", self.gallery),
                   mock.patch.object(imagegen, "LORA_OWNERS", os.path.join(self.gallery, "lora-owners.json")),
                   mock.patch.object(imagegen, "sampler_options",
                                     return_value=(imagegen.FALLBACK_SAMPLERS, imagegen.FALLBACK_SCHEDULERS)),
                   mock.patch.object(imagegen, "free_gb", return_value=100),
                   mock.patch.object(imagegen, "models", return_value=fake_models())]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        self.put("Style.safetensors", A, {"title": "Watercolor Style", "trigger_words": ["wcstyle", "paint"],
                                          "default_weight": 0.7})
        self.put("Other.safetensors", B)
        self.svc = imagegen.Service.__new__(imagegen.Service)  # no worker threads
        self.svc.jobs, self.svc.version, self.svc.avg_step_s = [], 0, 4.0
        import threading
        self.svc.cond = threading.Condition()
        self.svc.downloads, self.svc.loaded = imagegen.Downloads(self.svc), False
        self.svc.loaded_model, self.svc.step_s = None, {}
        p = mock.patch.object(imagegen, "SERVICE", self.svc)
        p.start()
        self.addCleanup(p.stop)
        self.saved = []

    def put(self, name, owner, meta=None):
        with open(os.path.join(self.loras, name), "wb") as f:
            f.write(b"x")
        if meta:
            with open(imagegen._lora_meta_path(name), "w") as f:
                json.dump(meta, f)
        imagegen.claim_lora(owner, name)
        d = imagegen._load_owners()
        d[name] = [imagegen._owner_hash(owner)]
        imagegen._save_owners(d)

    def run_tool(self, name, args, settings=None, **kw):
        return imageskill.run_tool(name, args, A, settings or {}, put_settings=self.saved.append, **kw)

    # -- settings
    def test_settings_read(self):
        text, ui = self.run_tool("image_settings", {})
        d = json.loads(text)
        self.assertEqual([l["name"] for l in d["installed_loras"]], ["Style"])  # not B's LoRA
        self.assertEqual(d["steps"], imagegen.DEFAULTS["steps"])
        self.assertIn("euler", d["samplers"])
        self.assertEqual(self.saved, [])

    def test_settings_set_loras_and_size(self):
        cur = {"image": {"prompt": "kept", "count": 3, "steps": 20}}
        text, ui = self.run_tool("image_settings", {"set": {"loras": [{"name": "watercolor style"}],
                                                            "orientation": "portrait", "steps": 99}}, cur)
        self.assertTrue(ui["ok"], text)
        img = self.saved[-1]["image"]
        self.assertEqual(img["loras"], [{"name": "Style.safetensors", "weight": 0.7}])
        self.assertEqual((img["width"], img["height"], img["steps"]), (1088, 1472, 60))
        self.assertEqual((img["prompt"], img["count"]), ("kept", 3))  # Image mode's own keys stay
        self.assertEqual(ui["image_settings"], img)

    def test_settings_reject_unknown(self):
        text, ui = self.run_tool("image_settings", {"set": {"loras": [{"name": "Other"}]}})
        self.assertFalse(ui["ok"])
        self.assertIn("isn't installed", text)
        text, ui = self.run_tool("image_settings", {"set": {"sampler": "nope"}})
        self.assertFalse(ui["ok"])
        text, ui = self.run_tool("image_settings", {"set": {"width": 2048, "height": 2048}})
        self.assertFalse(ui["ok"])
        self.assertEqual(self.saved, [])

    # -- queue
    def test_character_schemas_and_chat_generation(self):
        gen = imagegen._build_tools(A)[0][0]["function"]["parameters"]["properties"]
        queue = next(t["function"] for t in imageskill.TOOLS if t["function"]["name"] == "queue_images")
        task = queue["parameters"]["properties"]["tasks"]["items"]["properties"]
        self.assertEqual(gen["characters"], task["characters"])
        self.assertEqual(gen["characters"]["maxItems"], 4)
        chars = [{"gender": "girl", "prompt": "red hair", "negative": "glasses", "position": "ml"},
                 {"gender": "boy", "prompt": "blue hair", "position": "mr"}]
        settings = {"image": {"characters": [{"prompt": "stale"}]}}

        with mock.patch.object(imagegen, "regional_ok", return_value=True):
            text, ui = self.run_tool("queue_images", {"tasks": [{"prompt": "park", "characters": chars}]}, settings)
        self.assertTrue(ui["ok"], text)
        queued = self.svc.jobs[0].params
        self.assertTrue(queued["regional"])
        self.assertEqual([c["position"] for c in queued["characters"]], ["ml", "mr"])
        self.assertEqual(queued["characters"][0]["negative"], "glasses")
        self.assertIn("regional conditioning", text)
        self.assertIn("red hair", text)

        job = mock.Mock(status="done", image={"id": "img", "w": 1280, "h": 1280}, id="job")
        job.public.return_value = {"status": "done"}
        with mock.patch.object(imagegen, "regional_ok", return_value=False), \
             mock.patch.object(self.svc, "submit", return_value=[job]) as submit:
            text, ui = imagegen.run_tool("generate_image", {"prompt": "park", "characters": chars}, A, settings)
        self.assertTrue(ui["ok"], text)
        generated = submit.call_args.args[1]
        self.assertFalse(generated["regional"])
        self.assertEqual([c["prompt"] for c in generated["characters"]], ["red hair", "blue hair"])
        self.assertEqual(generated["characters"][1]["position"], "mr")
        self.assertIn("combined without regional conditioning", text)
        self.assertIn("glasses", imagegen.final_prompts(generated)[1])

        with mock.patch.object(self.svc, "submit", return_value=[job]) as submit:
            imagegen.run_tool("generate_image", {"prompt": "park"}, A, settings)
        self.assertEqual(submit.call_args.args[1]["characters"], [])

    def test_queue_tasks(self):
        settings = {"image": {"loras": [{"name": "Style.safetensors", "weight": 0.5}], "width": 1280, "height": 1280}}
        text, ui = self.run_tool("queue_images", {"tasks": [
            {"prompt": "1girl, solo", "count": 3, "seed": 10, "orientation": "landscape"},
            {"prompt": "1boy", "loras": []}]}, settings)
        self.assertTrue(ui["ok"], text)
        self.assertEqual(len(ui["jobs"]), 4)
        self.assertEqual([j.params["seed"] for j in self.svc.jobs[:3]], [10, 11, 12])
        self.assertEqual((self.svc.jobs[0].params["width"], self.svc.jobs[0].params["height"]), (1472, 1088))
        self.assertEqual(self.svc.jobs[0].params["loras"], [{"name": "Style.safetensors", "weight": 0.5}])
        self.assertEqual(self.svc.jobs[3].params["loras"], [])
        self.assertTrue(all(j.source == "chat" and j.owner == A for j in self.svc.jobs))

    def test_queue_from_description_adds_trigger(self):
        with mock.patch.object(imageskill, "check_tags", side_effect=lambda t, k: (t, [], [], True)):
            text, ui = self.run_tool("queue_images", {"tasks": [{"description": "a cat", "loras": [{"name": "Style"}]}]},
                                     llm=lambda m, n: "no humans, cat")
        self.assertTrue(ui["ok"], text)
        self.assertEqual(self.svc.jobs[0].params["prompt"], "no humans, cat, wcstyle")
        # the user's default LoRA applies, but its trigger word isn't added on its own
        settings = {"image": {"loras": [{"name": "Style.safetensors", "weight": 1}]}}
        with mock.patch.object(imageskill, "check_tags", side_effect=lambda t, k: (t, [], [], True)):
            self.run_tool("queue_images", {"tasks": [{"description": "a dog"}]}, settings, llm=lambda m, n: "dog")
        self.assertEqual((self.svc.jobs[1].params["prompt"], len(self.svc.jobs[1].params["loras"])), ("dog", 1))

    def test_queue_limits_and_validation(self):
        text, ui = self.run_tool("queue_images", {"tasks": [{"prompt": "a", "count": 8}] * 3})
        self.assertFalse(ui["ok"])
        text, ui = self.run_tool("queue_images", {"tasks": [{"prompt": "a"}, {"negative_prompt": "b"}]})
        self.assertFalse(ui["ok"])
        self.assertEqual(self.svc.jobs, [])  # nothing queued when any task is bad

    def test_queue_status_and_cancel(self):
        self.run_tool("queue_images", {"tasks": [{"prompt": "a", "count": 2}]})
        other = imagegen.RenderJob(B, dict(self.svc.jobs[0].params), "image")
        self.svc.jobs.append(other)
        text, ui = self.run_tool("image_queue", {})
        d = json.loads(text)
        self.assertEqual([r["position"] for r in d["jobs"]], [1, 2])
        mine = [j.id for j in self.svc.jobs if j.owner == A]
        text, ui = self.run_tool("image_queue", {"action": "cancel", "jobs": [mine[0], other.id]})
        self.assertIn("Cancelled 1 image.", text)
        self.assertEqual(other.status, "queued")  # another account's job is out of reach
        self.run_tool("image_queue", {"action": "cancel", "jobs": ["all"]})
        self.assertEqual([j.status for j in self.svc.jobs], ["cancelled", "cancelled", "queued"])

    def test_remove_lora_drops_default(self):
        settings = {"image": {"loras": [{"name": "Style.safetensors", "weight": 1}], "steps": 12}}
        text, ui = self.run_tool("remove_lora", {"name": "Style"}, settings)
        self.assertTrue(ui["ok"], text)
        self.assertEqual(imagegen.list_loras(A), [])
        self.assertEqual(self.saved[-1]["image"], {"loras": [], "steps": 12})

    def test_images_for_jobs(self):
        d = imagegen._owner_dir(A)
        with open(os.path.join(d, "20261204-120000-abcdef.json"), "w") as f:
            json.dump({"id": "20261204-120000-abcdef", "job": "rAbCdEfGh12", "width": 1280, "height": 896}, f)
        got = imageskill.images_for_jobs(A, ["rAbCdEfGh12", "rMissing123", "../etc"])
        self.assertEqual(got, {"rAbCdEfGh12": {"id": "20261204-120000-abcdef", "w": 1280, "h": 896},
                               "rMissing123": None})
        self.assertEqual(imageskill.images_for_jobs(B, ["rAbCdEfGh12"]), {"rAbCdEfGh12": None})


if __name__ == "__main__":
    unittest.main()
