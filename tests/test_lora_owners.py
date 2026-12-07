"""Each account has its own LoRA list over one shared folder.  Run:  venv/bin/python -m unittest discover tests"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.image import imagegen  # noqa: E402

A, B = "a@example.com", "b@example.com"


def fake_models():
    """The built-in models, as if their files were installed (CI has none)."""
    return {k: dict(v, id=k) for k, v in imagegen.BUILTIN_MODELS.items()}


class LoraOwners(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.loras = os.path.join(self.tmp.name, "loras")
        self.gallery = os.path.join(self.tmp.name, "gallery")
        os.makedirs(self.loras)
        os.makedirs(self.gallery)
        self.patches = [mock.patch.object(imagegen, "LORA_DIR", self.loras),
                        mock.patch.object(imagegen, "GALLERY", self.gallery),
                        mock.patch.object(imagegen, "LORA_OWNERS", os.path.join(self.gallery, "lora-owners.json")),
                        mock.patch.object(imagegen, "models", return_value=fake_models())]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def put(self, name):
        with open(os.path.join(self.loras, name), "wb") as f:
            f.write(b"x")

    def names(self, owner):
        return [l["name"] for l in imagegen.list_loras(owner)]

    def test_unrecorded_files_go_to_accounts_that_used_image_mode(self):
        imagegen._owner_dir(A)
        self.put("old.safetensors")
        self.assertEqual(self.names(A), ["old.safetensors"])
        self.assertEqual(self.names(B), [])      # B never opened Image mode
        imagegen._owner_dir(B)
        self.assertEqual(self.names(B), [])      # recorded already: B doesn't get it later

    def test_claim_and_remove_per_account(self):
        imagegen._owner_dir(A)
        self.put("x.safetensors")
        imagegen.claim_lora(B, "x.safetensors")
        self.assertEqual(self.names(B), ["x.safetensors"])
        imagegen.delete_lora(A, "x.safetensors")
        self.assertEqual(self.names(A), [])
        self.assertTrue(os.path.exists(os.path.join(self.loras, "x.safetensors")))   # B still has it
        imagegen.delete_lora(B, "x.safetensors")
        self.assertFalse(os.path.exists(os.path.join(self.loras, "x.safetensors")))  # nobody has it: gone
        self.assertEqual(imagegen._owners(), {})

    def test_cannot_remove_or_use_someone_elses(self):
        imagegen._owner_dir(A)
        self.put("x.safetensors")
        with self.assertRaises(imagegen.ImageError):
            imagegen.delete_lora(B, "x.safetensors")
        self.assertTrue(os.path.exists(os.path.join(self.loras, "x.safetensors")))
        with mock.patch.object(imagegen, "sampler_options", return_value=(["euler_ancestral"], ["normal"])):
            p = {"prompt": "cat", "loras": [{"name": "x.safetensors"}]}
            self.assertEqual(imagegen.normalize(p, owner=A)["loras"][0]["name"], "x.safetensors")
            with self.assertRaises(imagegen.ImageError):
                imagegen.normalize(p, owner=B)

    def test_owner_keys_ignore_case(self):
        imagegen._owner_dir(A)
        self.put("x.safetensors")
        self.assertEqual(self.names(A.upper()), ["x.safetensors"])

    def test_tools_list_only_own_loras(self):
        imagegen._owner_dir(A)
        self.put("mine.safetensors")
        desc = lambda o: imagegen.tools_for(False, o)[0]["function"]["description"]  # noqa: E731
        self.assertIn("mine", desc(A))
        self.assertNotIn("mine", desc(B))

    def test_deleted_file_drops_its_record(self):
        imagegen._owner_dir(A)
        self.put("x.safetensors")
        imagegen.list_loras(A)
        os.remove(os.path.join(self.loras, "x.safetensors"))
        self.assertEqual(imagegen._owners(), {})


if __name__ == "__main__":
    unittest.main()
