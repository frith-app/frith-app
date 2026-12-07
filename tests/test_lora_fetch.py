"""Chat renders that need a LoRA from Civitai download it first and say which LoRAs they use.
Run:  venv/bin/python -m unittest discover tests"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.image import imagegen  # noqa: E402

A = "a@example.com"


class Links:
    def __init__(self, *urls):
        self.urls = set(urls)


class FetchLoras(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.loras = os.path.join(self.tmp.name, "loras")
        self.gallery = os.path.join(self.tmp.name, "gallery")
        os.makedirs(self.loras)
        os.makedirs(self.gallery)
        for p in [mock.patch.object(imagegen, "LORA_DIR", self.loras),
                  mock.patch.object(imagegen, "GALLERY", self.gallery),
                  mock.patch.object(imagegen, "LORA_OWNERS", os.path.join(self.gallery, "lora-owners.json"))]:
            p.start()
            self.addCleanup(p.stop)
        self.put("Have.safetensors", {"title": "Installed One", "base_model": "Illustrious"})
        self.family = imagegen.lora_family("Illustrious")
        self.events = []

    def put(self, name, meta):
        with open(os.path.join(self.loras, name), "wb") as f:
            f.write(b"x")
        with open(imagegen._lora_meta_path(name), "w") as f:
            json.dump(meta, f)
        d = imagegen._load_owners()
        d[name] = [imagegen._owner_hash(A)]
        imagegen._save_owners(d)

    def fake_download(self, finish_after=0.6, fail=None):
        dl = {"name": "New.safetensors", "title": "Brand New", "done_bytes": 0, "size": 1000, "status": "downloading"}

        def run():
            for _ in range(3):
                time.sleep(finish_after / 3)
                dl["done_bytes"] += 300
            if fail:
                dl.update(status="error", error=fail)
                return
            self.put("New.safetensors", {"title": "Brand New", "base_model": "Illustrious"})
            dl["status"] = "done"
        threading.Thread(target=run, daemon=True).start()
        return dl

    def test_installed_names_pass_through(self):
        with mock.patch.object(imagegen, "start_lora_download") as start:
            out = imagegen.fetch_tool_loras(A, [{"name": "Have.safetensors", "weight": 0.5}], self.family)
        start.assert_not_called()
        self.assertEqual(out, [{"name": "Have.safetensors", "weight": 0.5}])

    def test_downloads_first_and_reports_progress(self):
        link = "https://civitai.com/models/12345"
        with mock.patch.object(imagegen, "start_lora_download", side_effect=lambda *a, **k: self.fake_download()) as start:
            out = imagegen.fetch_tool_loras(A, [{"name": "Have.safetensors"}, {"civitai": link, "weight": 0.8}],
                                            self.family, Links(link), True, self.events.append)
        self.assertEqual(start.call_args.kwargs, {"reuse": True, "family": self.family})
        self.assertEqual(out, [{"name": "Have.safetensors"}, {"name": "New.safetensors", "fetched": True, "weight": 0.8}])
        self.assertTrue(self.events)
        first = self.events[0]
        self.assertEqual(first["download"]["title"], "Brand New")
        self.assertEqual(first["download"]["size"], 1000)
        self.assertEqual(first["loras"][0]["title"], "Installed One")
        self.assertEqual(first["loras"][1], {"title": "Brand New", "weight": 0.8, "downloading": True})
        self.assertGreater(max(e["download"]["done"] for e in self.events), 0)

    def test_a_civitai_link_in_name_counts(self):
        link = "https://civitai.com/models/12345?modelVersionId=99"
        with mock.patch.object(imagegen, "start_lora_download", side_effect=lambda *a, **k: self.fake_download(0.1)):
            out = imagegen.fetch_tool_loras(A, [{"name": link}], self.family, Links(link))
        self.assertEqual(out, [{"name": "New.safetensors", "fetched": True}])

    def test_only_links_from_the_user_or_search(self):
        with mock.patch.object(imagegen, "start_lora_download") as start:
            with self.assertRaisesRegex(imagegen.ImageError, "civitai_search"):
                imagegen.fetch_tool_loras(A, [{"civitai": "https://civitai.com/models/777"}], self.family, Links())
            with self.assertRaisesRegex(imagegen.ImageError, "Internet access is off"):
                imagegen.fetch_tool_loras(A, [{"civitai": "777"}], self.family, None, web=False)
        start.assert_not_called()

    def test_failed_download_and_stop(self):
        with mock.patch.object(imagegen, "start_lora_download", side_effect=lambda *a, **k: self.fake_download(0.1, "nope")):
            with self.assertRaisesRegex(imagegen.ImageError, "nope"):
                imagegen.fetch_tool_loras(A, [{"civitai": "777"}], self.family)
        with mock.patch.object(imagegen, "start_lora_download", side_effect=lambda *a, **k: self.fake_download(5)):
            self.assertIsNone(imagegen.fetch_tool_loras(A, [{"civitai": "777"}], self.family, should_stop=lambda: True))

    def test_trigger_words_of_fetched_loras_join_the_prompt(self):
        self.put("Trig.safetensors", {"title": "T", "base_model": "Illustrious", "trigger_words": ["trigx", "other"]})
        items = [{"name": "Trig.safetensors", "fetched": True}, {"name": "Have.safetensors", "fetched": True}]
        self.assertEqual(imagegen.with_trigger_words("1girl, solo,", items, A), "1girl, solo, trigx")
        self.assertEqual(imagegen.with_trigger_words("1girl, TrigX", items, A), "1girl, TrigX")
        self.assertEqual(imagegen.with_trigger_words("1girl", [{"name": "Trig.safetensors"}], A), "1girl")

    def test_lora_labels(self):
        self.assertEqual(imagegen.lora_labels([{"name": "Have.safetensors", "weight": 0.7},
                                               {"name": "Gone.safetensors", "weight": 1}], A),
                         [{"title": "Installed One", "weight": 0.7}, {"title": "Gone", "weight": 1}])


class SystemPrompt(unittest.TestCase):
    def test_every_model_builds_the_skill_prompt(self):
        from shiel.image import imageskill
        for mid in imagegen.BUILTIN_MODELS:
            self.assertIn("civitai field", imageskill.system_prompt({"image": {"model": mid}}), mid)


class StartDownload(unittest.TestCase):
    INFO = {"model_id": 1, "version_id": 2, "title": "X", "version": "v1", "base_model": "Pony",
            "trigger_words": [], "images": [], "url": "u", "file": {"sizeKB": 10, "hashes": {}, "name": "x.safetensors"}}

    def test_wrong_family_is_refused_before_downloading(self):
        with mock.patch.object(imagegen, "resolve_lora", return_value=dict(self.INFO, base_model="Flux.1 D")):
            with self.assertRaisesRegex(imagegen.ImageError, "made for Flux.1 D"):
                imagegen.start_lora_download(A, "1", family=imagegen.lora_family("Illustrious"))

    def test_reuse_joins_a_running_download(self):
        running = {"id": "d1", "owner": A, "version_id": 2, "status": "downloading", "size": 10, "done_bytes": 0,
                   "name": "x.safetensors"}
        installed = {k: dict(v, id=k) for k, v in imagegen.BUILTIN_MODELS.items()}   # an SDXL model takes Pony LoRAs
        with mock.patch.object(imagegen, "resolve_lora", return_value=self.INFO), \
                mock.patch.object(imagegen, "models", return_value=installed), \
                mock.patch.object(imagegen, "free_gb", return_value=100), \
                mock.patch.object(imagegen.SERVICE.downloads, "active", return_value=[running]):
            self.assertIs(imagegen.start_lora_download(A, "1", reuse=True), running)
            with self.assertRaisesRegex(imagegen.ImageError, "already downloading"):
                imagegen.start_lora_download(A, "1")


if __name__ == "__main__":
    unittest.main()
