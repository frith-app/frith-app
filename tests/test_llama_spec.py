"""Installed llama-servers draft from text already in the chat (--spec-type ngram-mod), when the build can."""
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import hermetic  # noqa: E402,F401  (first: a scratch config dir)
import engine_bench  # noqa: E402
import setup_apply  # noqa: E402

PATHS = {"bin_dir": "/app/bin", "config_dir": "/cfg", "app_dir": "/app", "models_dir": "/models"}


def _stack(**extra):
    return {"llama_bin": "/app/bin/llama-server", "model_path": "/m/model.gguf", "model_id": "m", **extra}


def _help(text):
    def run(argv, **kw):
        return subprocess.CompletedProcess(argv, 0, stdout=text, stderr="")
    return run


class ProbeTest(unittest.TestCase):
    def test_a_build_that_lists_ngram_mod_gets_it(self):
        run = _help("--spec-type none,draft-mtp,ngram-mod,ngram-cache")
        self.assertEqual(setup_apply.llama_spec_type("/app/bin/llama-server", PATHS, run=run), "ngram-mod")

    def test_an_older_build_gets_nothing(self):
        run = _help("--draft-max N   number of tokens to draft")
        self.assertEqual(setup_apply.llama_spec_type("/app/bin/llama-server", PATHS, run=run), "")

    def test_a_build_that_cannot_run_gets_nothing(self):
        def run(argv, **kw):
            raise OSError("exec format error")
        self.assertEqual(setup_apply.llama_spec_type("/app/bin/llama-server", PATHS, run=run), "")


class ArgsTest(unittest.TestCase):
    def test_managed_server_passes_the_stack_setting(self):
        args = setup_apply.llama_server_args(_stack(spec_type="ngram-mod"), PATHS)
        self.assertEqual(args[args.index("--spec-type") + 1], "ngram-mod")

    def test_a_stack_without_the_setting_is_unchanged(self):
        self.assertNotIn("--spec-type", setup_apply.llama_server_args(_stack(), PATHS))

    def test_benchmarked_llama_engine_passes_it_too(self):
        engine = {"family": "llama", "bin": "/app/bin/llama-server", "model_path": "/m/model.gguf", "dir": "/app"}
        spec = engine_bench.engine_launch_spec(engine, _stack(spec_type="ngram-mod"), PATHS,
                                               host="127.0.0.1", port=8080)
        self.assertEqual(spec["argv"][spec["argv"].index("--spec-type") + 1], "ngram-mod")


if __name__ == "__main__":
    unittest.main()
