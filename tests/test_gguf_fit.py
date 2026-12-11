"""GGUF header parsing, exact KV/MoE fit math, and reuse of local GGUF files in setup.

Hermetic: synthetic GGUF bytes are built here; no network (HTTP is faked).
"""
import io
import json
import os
import struct
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import gguf_header as gh  # noqa: E402
import setup_apply  # noqa: E402
import setup_plan  # noqa: E402

CATALOG = json.load(open(os.path.join(ROOT, "catalog.json"), encoding="utf-8"))


# ------------------------------------------------------------------ synthetic GGUF writer

def _s(text, version=3):
    b = text.encode("utf-8")
    return struct.pack("<I" if version == 1 else "<Q", len(b)) + b


def _val(t, v, version=3):
    if t == gh.T_STRING:
        return _s(v, version)
    if t == gh.T_ARRAY:
        et, items = v
        out = struct.pack("<I", et) + struct.pack("<I" if version == 1 else "<Q", len(items))
        return out + b"".join(_val(et, x, version) for x in items)
    return struct.pack(gh._SCALAR[t], v)


def make_gguf(kvs, version=3, tensor_count=0):
    """kvs: list of (key, type, value); arrays as (key, T_ARRAY, (elem_type, [items]))."""
    n = "<I" if version == 1 else "<Q"
    out = b"GGUF" + struct.pack("<I", version) + struct.pack(n, tensor_count) + struct.pack(n, len(kvs))
    for key, t, v in kvs:
        out += _s(key, version) + struct.pack("<I", t) + _val(t, v, version)
    return out + b"\0" * 64   # stand-in for tensor infos


def llama_like(arch="qwen3", layers=36, heads=32, kv_heads=8, embd=4096, key_len=128, extra=(), vocab=0):
    kvs = [
        ("general.architecture", gh.T_STRING, arch),
        ("general.name", gh.T_STRING, "Test Model"),
        ("general.size_label", gh.T_STRING, "8B"),
        (f"{arch}.block_count", gh.T_UINT32, layers),
        (f"{arch}.context_length", gh.T_UINT32, 40960),
        (f"{arch}.embedding_length", gh.T_UINT32, embd),
        (f"{arch}.attention.head_count", gh.T_UINT32, heads),
        (f"{arch}.attention.head_count_kv", gh.T_UINT32, kv_heads),
    ]
    if key_len:
        kvs += [(f"{arch}.attention.key_length", gh.T_UINT32, key_len),
                (f"{arch}.attention.value_length", gh.T_UINT32, key_len)]
    kvs += list(extra)
    if vocab:
        kvs += [("tokenizer.ggml.model", gh.T_STRING, "gpt2"),
                ("tokenizer.ggml.tokens", gh.T_ARRAY, (gh.T_STRING, [f"tok{i}" for i in range(vocab)])),
                ("tokenizer.ggml.token_type", gh.T_ARRAY, (gh.T_INT32, [1] * vocab))]
    return kvs


# ------------------------------------------------------------------ parser

class ParserTests(unittest.TestCase):
    def test_v3_scalars_strings_and_array_skip(self):
        kvs = llama_like(extra=[("x.flag", gh.T_BOOL, True), ("x.f", gh.T_FLOAT32, 0.5),
                                ("x.u64", gh.T_UINT64, 1 << 40), ("x.i8", gh.T_INT8, -3)], vocab=5000)
        res = gh.parse_metadata(make_gguf(kvs, version=3, tensor_count=7))
        self.assertTrue(res["complete"])
        self.assertEqual(res["version"], 3)
        self.assertEqual(res["tensor_count"], 7)
        kv = res["kv"]
        self.assertEqual(kv["general.architecture"], "qwen3")
        self.assertEqual(kv["qwen3.block_count"], 36)
        self.assertIs(kv["x.flag"], True)
        self.assertAlmostEqual(kv["x.f"], 0.5)
        self.assertEqual(kv["x.u64"], 1 << 40)
        self.assertEqual(kv["x.i8"], -3)
        # tokenizer arrays are skipped by length, not materialized
        self.assertNotIn("tokenizer.ggml.tokens", kv)
        self.assertNotIn("tokenizer.ggml.token_type", kv)

    def test_v2_and_v1_headers(self):
        for v in (1, 2):
            res = gh.parse_metadata(make_gguf(llama_like(), version=v))
            self.assertEqual(res["version"], v)
            self.assertEqual(res["kv"]["qwen3.attention.head_count_kv"], 8)

    def test_large_array_is_skipped_even_when_wanted(self):
        big = [1] * (gh.MAX_KEPT_ARRAY + 1)
        kvs = [("general.architecture", gh.T_STRING, "a"), ("a.big", gh.T_ARRAY, (gh.T_UINT32, big)),
               ("a.small", gh.T_ARRAY, (gh.T_UINT32, [1, 2, 3])), ("a.after", gh.T_UINT32, 9)]
        kv = gh.parse_metadata(make_gguf(kvs), want=lambda k: True)["kv"]
        self.assertIsNone(kv["a.big"])
        self.assertEqual(kv["a.small"], [1, 2, 3])
        self.assertEqual(kv["a.after"], 9)

    def test_nested_array_skip(self):
        kvs = [("general.architecture", gh.T_STRING, "a"),
               ("tokenizer.nested", gh.T_ARRAY, (gh.T_ARRAY, [(gh.T_STRING, ["x", "yy"]), (gh.T_UINT8, [1, 2])])),
               ("a.block_count", gh.T_UINT32, 4)]
        kv = gh.parse_metadata(make_gguf(kvs))["kv"]
        self.assertEqual(kv["a.block_count"], 4)

    def test_truncated_buffer_signals_need_more(self):
        data = make_gguf(llama_like(vocab=2000))
        for cut in (2, 10, 30, 200, len(data) // 2):
            with self.assertRaises(gh.NeedMore) as cm:
                gh.parse_metadata(data[:cut])
            self.assertGreater(cm.exception.need, cut)

    def test_stop_at_tokenizer_needs_only_prefix(self):
        data = make_gguf(llama_like(vocab=20000))
        tok_at = data.index(b"tokenizer.ggml.model") + 64
        res = gh.parse_metadata(data[:tok_at], stop=gh.default_stop)
        self.assertFalse(res["complete"])
        self.assertTrue(res["stopped"])
        self.assertEqual(res["kv"]["qwen3.block_count"], 36)

    def test_not_gguf(self):
        with self.assertRaises(gh.NotGGUF):
            gh.parse_metadata(b"PK\x03\x04" + b"\0" * 40)
        with self.assertRaises(gh.NotGGUF):
            gh.parse_metadata(b"GGUF" + struct.pack("<I", 9) + b"\0" * 40)

    def test_shard_names(self):
        self.assertEqual(gh.first_shard("m/Q4_K_M/x-Q4_K_M-00003-of-00004.gguf"), "m/Q4_K_M/x-Q4_K_M-00001-of-00004.gguf")
        self.assertEqual(gh.first_shard("x.gguf"), "x.gguf")
        self.assertTrue(gh.is_split_shard("a-00001-of-00002.gguf"))

    def test_size_label(self):
        self.assertEqual(gh.parse_size_label("30B-A3B"), (30.0, 3.0))
        self.assertEqual(gh.parse_size_label("8x7B"), (None, None))      # NxM totals are unreliable
        self.assertEqual(gh.parse_size_label("256x23B"), (None, None))
        self.assertEqual(gh.parse_size_label("135M")[0], 0.135)
        self.assertEqual(gh.parse_size_label("weird"), (None, None))


# ------------------------------------------------------------------ facts

class FactsTests(unittest.TestCase):
    def facts(self, kvs, **kw):
        return gh.model_facts(gh.parse_metadata(make_gguf(kvs))["kv"], **kw)

    def test_dense_gqa_kv_per_token(self):
        f = self.facts(llama_like())  # Qwen3-8B shape
        self.assertEqual(f["kvBytesPerToken"], 36 * 8 * (128 + 128) * 2)   # 147456
        self.assertEqual(f["kvKB"], 144.0)
        self.assertEqual(f["swaBytesPerToken"], 0)
        self.assertEqual(f["ctxTrain"], 40960)
        self.assertIsNone(f["moe"])
        self.assertEqual(f["params"], 8.0)

    def test_key_length_falls_back_to_embedding_over_heads(self):
        f = self.facts(llama_like(arch="llama", layers=32, heads=32, kv_heads=8, embd=4096, key_len=0))
        self.assertEqual(f["kvBytesPerToken"], 32 * 8 * (128 + 128) * 2)

    def test_per_layer_kv_heads_array_with_zero_layers(self):
        arr = [8, 0] * 8   # attention on even layers only
        f = self.facts(llama_like(arch="x", layers=16, extra=[]) [:-4 - 2] + [
            ("x.attention.head_count", gh.T_UINT32, 32),
            ("x.attention.head_count_kv", gh.T_ARRAY, (gh.T_UINT32, arr)),
            ("x.attention.key_length", gh.T_UINT32, 128), ("x.attention.value_length", gh.T_UINT32, 128)])
        self.assertEqual(f["attnLayers"], 8)
        self.assertEqual(f["kvBytesPerToken"], 8 * 8 * 256 * 2)

    def test_gemma3_sliding_window_pattern(self):
        f = self.facts(llama_like(arch="gemma3", layers=62, heads=32, kv_heads=16, embd=5376, key_len=256,
                                  extra=[("gemma3.attention.sliding_window", gh.T_UINT32, 1024)]))
        self.assertEqual(f["swaLayers"], 52)          # 5 of every 6 layers
        self.assertEqual(f["swaWindow"], 1024)
        self.assertEqual(f["kvBytesPerToken"], 10 * 16 * 512 * 2)
        self.assertEqual(f["swaBytesPerToken"], 52 * 16 * 512 * 2)

    def test_explicit_swa_pattern_array(self):
        f = self.facts(llama_like(arch="y", layers=4, extra=[
            ("y.attention.sliding_window", gh.T_UINT32, 4096),
            ("y.attention.sliding_window_pattern", gh.T_ARRAY, (gh.T_BOOL, [True, False]))]))
        self.assertEqual(f["swaLayers"], 2)

    def test_recurrent_layers_array(self):
        f = self.facts(llama_like(arch="z", layers=4, extra=[
            ("z.attention.recurrent_layers", gh.T_ARRAY, (gh.T_BOOL, [True, True, True, False]))]))
        self.assertEqual(f["attnLayers"], 1)

    def test_hybrid_full_attention_interval(self):
        f = self.facts(llama_like(arch="qwen3next", layers=48, kv_heads=2, key_len=256,
                                  extra=[("qwen3next.full_attention_interval", gh.T_UINT32, 4)]))
        self.assertEqual(f["attnLayers"], 12)
        self.assertEqual(f["kvBytesPerToken"], 12 * 2 * 512 * 2)

    def test_moe_counts(self):
        kvs = llama_like(arch="qwen3moe", layers=48, heads=32, kv_heads=4, embd=2048, extra=[
            ("qwen3moe.expert_count", gh.T_UINT32, 128), ("qwen3moe.expert_used_count", gh.T_UINT32, 8),
            ("qwen3moe.expert_feed_forward_length", gh.T_UINT32, 768)])
        kvs[2] = ("general.size_label", gh.T_STRING, "30B-A3B")
        f = self.facts(kvs)
        self.assertEqual(f["kvKB"], 96.0)
        self.assertEqual(f["moe"]["experts"], 128)
        self.assertEqual(f["moe"]["activeParams"], 3.0)
        expected = 48 * 128 * 3 * 2048 * 768 / 1e9 / 30.0
        self.assertAlmostEqual(f["moe"]["expertFrac"], expected, places=3)

    def test_params_from_file_size_without_label(self):
        kvs = [k for k in llama_like() if k[0] != "general.size_label"]
        f = self.facts(kvs, file_bytes=int(4.85e9), bpw=4.85)
        self.assertEqual(f["params"], 8.0)

    def test_mla_cache(self):
        f = self.facts(llama_like(arch="deepseek2", layers=4, extra=[
            ("deepseek2.attention.kv_lora_rank", gh.T_UINT32, 512), ("deepseek2.rope.dimension_count", gh.T_UINT32, 64)]))
        self.assertEqual(f["kvBytesPerToken"], 4 * (512 + 64) * 2)

    def test_missing_arch(self):
        self.assertIsNone(gh.model_facts({}))


# ------------------------------------------------------------------ HTTP header fetch (faked)

class FakeRange:
    def __init__(self, data, fail=False):
        self.data, self.fail, self.calls = data, fail, []

    def __call__(self, url, start, end, headers=None, timeout=3.0, catalog=None):
        self.calls.append((url, start, end, timeout))
        if self.fail:
            raise OSError("boom")
        return self.data[start:end + 1]


TREE = [
    {"type": "file", "path": "M-Q4_K_M.gguf", "size": 5_000_000_000, "lfs": {"size": 5_000_000_000}},
    {"type": "file", "path": "M-Q8_0-00002-of-00002.gguf", "size": 4_000_000_000},
    {"type": "file", "path": "M-Q8_0-00001-of-00002.gguf", "size": 4_500_000_000},
    {"type": "file", "path": "mmproj-F16.gguf", "size": 900_000_000},
]


class FetchTests(unittest.TestCase):
    def setUp(self):
        setup_apply._GGUF_CACHE.clear()

    def test_grows_range_until_metadata_read_and_caches(self):
        # ~70 KB of padding metadata before the arch keys forces a second, larger request.
        pad = [("general.pad", gh.T_ARRAY, (gh.T_STRING, ["p" * 60] * 1100))]
        kvs = [llama_like()[0]] + pad + llama_like()[1:] + [("tokenizer.ggml.tokens", gh.T_ARRAY, (gh.T_STRING, ["t"] * 200000))]
        data = make_gguf(kvs)
        fake = FakeRange(data)
        f = setup_apply.fetch_gguf_facts("o/r", "M-Q4_K_M.gguf", CATALOG, fetch_range=fake)
        self.assertEqual(f["kvKB"], 144.0)
        self.assertEqual([(c[1], c[2]) for c in fake.calls], [(0, 65535), (65536, 524287)])
        self.assertTrue(fake.calls[0][0].startswith("https://huggingface.co/o/r/resolve/main/"))
        self.assertLessEqual(fake.calls[0][3], 3.0)
        again = setup_apply.fetch_gguf_facts("o/r", "M-Q4_K_M.gguf", CATALOG, fetch_range=FakeRange(b"", fail=True))
        self.assertEqual(again, f)

    def test_split_reads_first_shard(self):
        fake = FakeRange(make_gguf(llama_like()))
        setup_apply.fetch_gguf_facts("o/r", "M-Q8_0-00002-of-00002.gguf", CATALOG, fetch_range=fake)
        self.assertIn("M-Q8_0-00001-of-00002.gguf", fake.calls[0][0])

    def test_failures_return_none(self):
        self.assertIsNone(setup_apply.fetch_gguf_facts("o/a", "x.gguf", CATALOG, fetch_range=FakeRange(b"", fail=True)))
        self.assertIsNone(setup_apply.fetch_gguf_facts("o/b", "x.gguf", CATALOG, fetch_range=FakeRange(b"not a gguf at all" * 10)))
        # short file that ends mid-metadata
        self.assertIsNone(setup_apply.fetch_gguf_facts("o/c", "x.gguf", CATALOG, fetch_range=FakeRange(make_gguf(llama_like())[:100])))
        # no time left
        self.assertIsNone(setup_apply.fetch_gguf_facts("o/d", "x.gguf", CATALOG, fetch_range=FakeRange(make_gguf(llama_like())), budget_s=0))

    def test_list_hf_repo_quants_adds_header_facts(self):
        fake = FakeRange(make_gguf(llama_like()))
        info = setup_apply.list_hf_repo_quants("o/r", CATALOG, fetch_json=lambda *a, **k: TREE, fetch_range=fake)
        self.assertEqual(set(info["quants"]), {"Q4_K_M", "Q8_0"})
        self.assertEqual(info["quants"]["Q8_0"]["bytes"], 8_500_000_000)
        self.assertEqual(info["gguf"]["kvKB"], 144.0)
        self.assertEqual(info["gguf"]["headerQuant"], "Q4_K_M")
        self.assertTrue(info["vision"])

    def test_list_hf_repo_quants_header_failure_is_silent(self):
        info = setup_apply.list_hf_repo_quants("o/z", CATALOG, fetch_json=lambda *a, **k: TREE, fetch_range=FakeRange(b"", fail=True))
        self.assertIsNone(info["gguf"])
        self.assertIn("Q4_K_M", info["quants"])

    def test_http_range_uses_range_header_and_allowlist(self):
        seen = {}

        class Resp(io.BytesIO):
            status = 206

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        class Opener:
            def open(self, req, timeout=None):
                seen["range"] = req.get_header("Range")
                seen["timeout"] = timeout
                return Resp(b"GGUF" + b"\0" * 100)

        with mock.patch.object(setup_apply.urllib.request, "build_opener", return_value=Opener()):
            out = setup_apply._http_range("https://huggingface.co/o/r/resolve/main/x.gguf", 0, 9, timeout=2.5, catalog=CATALOG)
        self.assertEqual(out, b"GGUF" + b"\0" * 6)
        self.assertEqual(seen, {"range": "bytes=0-9", "timeout": 2.5})
        with self.assertRaises(ValueError):
            setup_apply._http_range("https://evil.example/x.gguf", 0, 9, catalog=CATALOG)


# ------------------------------------------------------------------ planner

MAC = {"accel": "mac", "osKind": "mac", "pools": [{"id": "main", "label": "Unified memory", "gb": 64.0, "sys": 8.0}], "disk": 500}
RTX = {"accel": "cuda", "osKind": "linux", "disk": 500,
       "pools": [{"id": "vram", "label": "GPU", "gb": 24.0, "sys": 1.0}, {"id": "ram", "label": "RAM", "gb": 64.0, "sys": 6.0}]}


def custom_choices(gguf, files=None, **kw):
    c = {"backend": "managed", "model": "custom", "ctx": 32, "parallel": 2, "vision": False,
         "customModel": {"id": "m", "name": "o/M-GGUF", "repo": "o/M-GGUF", "params": (gguf or {}).get("params") or 8,
                         "moe": bool((gguf or {}).get("moe")), "kvKB": (gguf or {}).get("kvKB", 64), "gguf": gguf,
                         "files": files or {"Q4_K_M": {"gb": 4.68, "bytes": int(4.68 * 1024 ** 3),
                                                       "files": [{"path": "M-Q4_K_M.gguf", "size": int(4.68 * 1024 ** 3)}]}}}}
    c.update(kw)
    return c


class PlanTests(unittest.TestCase):
    def test_exact_kv_uses_llama_ctx_tokens(self):
        g = gh.model_facts(gh.parse_metadata(make_gguf(llama_like()))["kv"])
        model = setup_plan._find_model("custom", custom_choices(g), CATALOG)
        gb = setup_plan.kv_cache_gb(model, 32, 2, "f16")
        # -c is ctx per chat x chats: 32K x 2 tokens x 144 KiB = 9 GiB, + 1.2
        self.assertAlmostEqual(gb, 32 * 1024 * 2 * 147456 / 1024 ** 3 + 1.2, places=6)
        # the default cache type is q8_0: 34/64 of the f16 cache term
        self.assertAlmostEqual(setup_plan.kv_cache_gb(model, 32, 2), 9 * 34 / 64 + 1.2, places=6)
        # without header facts: the old heuristic
        model2 = setup_plan._find_model("custom", custom_choices(None), CATALOG)
        self.assertAlmostEqual(setup_plan.kv_cache_gb(model2, 32, 2, "f16"), 32 * 2 * 64 / 1024 + 1.2)

    def test_swa_layers_capped_at_window(self):
        m = {"kv": {"kvBytesPerToken": 1000, "swaBytesPerToken": 5000, "swaWindow": 1024}}
        tokens = 64 * 1024 * 2
        exp = (tokens * 1000 + (1024 * 2 + 512) * 5000) / 1024 ** 3 + 1.2
        self.assertAlmostEqual(setup_plan.kv_cache_gb(m, 64, 2, "f16"), exp)
        # the sliding-window term scales with the cache type too
        exp8 = (tokens * 1000 + (1024 * 2 + 512) * 5000) * 34 / 64 / 1024 ** 3 + 1.2
        self.assertAlmostEqual(setup_plan.kv_cache_gb(m, 64, 2), exp8)

    def test_kv_type_scales_only_the_cache_term(self):
        m = {"kv": {"kvBytesPerToken": 100000, "swaBytesPerToken": 0}}
        over = setup_plan.runtime_overhead_gb(64 * 1024 * 2)
        f16 = setup_plan.kv_cache_gb(m, 64, 2, "f16") - over
        self.assertAlmostEqual(setup_plan.kv_cache_gb(m, 64, 2, "q8_0") - over, f16 * 0.53125)
        self.assertAlmostEqual(setup_plan.kv_cache_gb(m, 64, 2, "q4_0") - over, f16 * 0.28125)
        self.assertAlmostEqual(setup_plan.kv_cache_gb(m, 64, 2, "bogus") - over, f16)   # unknown = f16
        self.assertAlmostEqual(setup_plan.kv_cache_gb(m, 64, 2, "") - over, f16)   # empty = f16
        self.assertAlmostEqual(setup_plan.kv_cache_gb(m, 64, 2, ("q8_0", "f16")) - over, f16 * (0.53125 + 1) / 2)
        self.assertAlmostEqual(setup_plan.kv_cache_gb(m, 64, 2) , setup_plan.kv_cache_gb(m, 64, 2, "q8_0"))
        k = {"kvKB": 64}
        self.assertAlmostEqual(setup_plan.kv_cache_gb(k, 32, 2, "q8_0") - setup_plan.runtime_overhead_gb(32 * 1024 * 2),
                               32 * 2 * 64 / 1024 * 0.53125)

    def test_kv_type_helpers(self):
        self.assertEqual(setup_plan.normalize_kv_type(" Q8_0 "), "q8_0")
        self.assertIsNone(setup_plan.normalize_kv_type("q3_k"))
        self.assertEqual(setup_plan.kv_types_from_args(["-ctk", "Q4_0", "--cache-type-v=q5_1"]), ("q4_0", "q5_1"))
        self.assertEqual(setup_plan.effective_kv_types(None, ["-ctv", "f16"]), ("f16", "f16"))   # one side set: the other follows
        self.assertEqual(setup_plan.effective_kv_types("f16", ["-ctk", "q4_0", "-ctv", "q8_0"]), ("q4_0", "q4_0"))
        self.assertTrue(setup_plan.kv_args_mixed(["-ctk", "f16", "-ctv", "q8_0"]))
        self.assertFalse(setup_plan.kv_args_mixed(["-ctk", "f16"]))
        self.assertEqual(setup_plan.catalog_kv_type({"kv_type": "F16"}), "f16")
        self.assertIsNone(setup_plan.catalog_kv_type({}))
        m = {"kvKB": 64, "kv_type": "f16"}   # catalog default drives the estimate when no type is given
        self.assertAlmostEqual(setup_plan.kv_cache_gb(m, 32, 2), setup_plan.kv_cache_gb(m, 32, 2, "f16"))

    def test_kv_type_choice_and_plan(self):
        g = gh.model_facts(gh.parse_metadata(make_gguf(llama_like()))["kv"])
        plan = setup_plan.build_plan(MAC, custom_choices(g, quant="Q4_K_M"), CATALOG)
        run = next(a for a in plan["actions"] if a["kind"] == "write_config")["params"]["llama_run"]
        self.assertEqual(run["kv_type"], "q8_0")
        plan = setup_plan.build_plan(MAC, custom_choices(g, quant="Q4_K_M", kvType="f16"), CATALOG)
        run = next(a for a in plan["actions"] if a["kind"] == "write_config")["params"]["llama_run"]
        self.assertEqual(run["kv_type"], "f16")
        stack = {"llama_bin": "/b/llama-server", "model_path": "/m.gguf", "model_id": "m", "llama_run": run}
        paths = {"bin_dir": "/b", "config_dir": "/c", "app_dir": "/a", "models_dir": "/m"}
        args = setup_apply.llama_server_args(stack, paths)
        self.assertEqual(args[args.index("-ctk") + 1], "f16")
        self.assertEqual(args[args.index("-ctv") + 1], "f16")
        stack["llama_run"] = {}
        args = setup_apply.llama_server_args(stack, paths)
        self.assertEqual(args[args.index("-ctk") + 1:args.index("-ctk") + 4:2], ["q8_0", "q8_0"])

    def test_desktop_wizard_plan_gives_gemma4_f16_kv(self):
        """The desktop app runs setup_server.py with the bundled setup_plan.py and catalog.json, so a
        catalog model with kv_type f16 gets f16 in both -ctk/-ctv and the memory estimate."""
        paths = {"bin_dir": "/b", "config_dir": "/c", "app_dir": "/a", "models_dir": "/m"}
        for mid in ("gemma-4-e4b", "gemma-4-12b", "gemma-4-26b-a4b"):
            c = {"backend": "managed", "model": mid, "ctx": 32, "parallel": 1, "vision": False}
            plan = setup_plan.build_plan(MAC, c, CATALOG)
            run = next(a for a in plan["actions"] if a["kind"] == "write_config")["params"]["llama_run"]
            self.assertEqual(run["kv_type"], "f16", mid)
            stack = {"llama_bin": "/b/llama-server", "model_path": "/m.gguf", "model_id": mid, "llama_run": run}
            args = setup_apply.llama_server_args(stack, paths)
            self.assertEqual((args[args.index("-ctk") + 1], args[args.index("-ctv") + 1]), ("f16", "f16"), mid)
            m = next(x for x in CATALOG["chat_models"] if x["id"] == mid)
            self.assertGreaterEqual(setup_plan.kv_cache_gb(m, 32, 1), setup_plan.kv_cache_gb(m, 32, 1, "q8_0"))
        # a model without a catalog kv_type keeps the default
        c = {"backend": "managed", "model": "qwen3-8b", "ctx": 32, "parallel": 1, "vision": False}
        run = next(a for a in setup_plan.build_plan(MAC, c, CATALOG)["actions"] if a["kind"] == "write_config")["params"]["llama_run"]
        self.assertEqual(run["kv_type"], "q8_0")

    def test_plan_ctx_matches_kv_math(self):
        g = gh.model_facts(gh.parse_metadata(make_gguf(llama_like()))["kv"])
        plan = setup_plan.build_plan(MAC, custom_choices(g, quant="Q4_K_M"), CATALOG)
        run = next(a for a in plan["actions"] if a["kind"] == "write_config")["params"]["llama_run"]
        self.assertEqual(run["ctx"], setup_plan.llama_ctx_tokens(32, 2))

    def test_moe_exact_offload_on_gpu(self):
        g = {"kvBytesPerToken": 98304, "swaBytesPerToken": 0, "swaWindow": 0, "kvKB": 96.0, "params": 30.0,
             "moe": {"experts": 128, "used": 8, "expertFrac": 0.95, "activeParams": 3.0, "moeLayers": 48, "leadingDense": 0}}
        files = {"Q8_0": {"gb": 30.25, "bytes": int(30.25 * 1024 ** 3), "files": []}}
        c = custom_choices(g, files=files, quant="Q8_0", ctx=32, parallel=1)
        lay = setup_plan.fit_layout(RTX, c, CATALOG, quant="Q8_0", with_images=False)
        self.assertEqual(lay["mode"], "offload")
        gpu = next(p for p in lay["pools"] if p["id"] == "vram")
        self.assertGreater(gpu["used"], 1.0 + 30.25 * 0.05)        # dense weights + some expert layers
        self.assertGreaterEqual(gpu["free"], 0)
        self.assertTrue(0 < lay["nCpuMoe"] < 48)
        plan = setup_plan.build_plan(RTX, c, CATALOG)
        run = next(a for a in plan["actions"] if a["kind"] == "write_config")["params"]["llama_run"]
        self.assertEqual(run["n_cpu_moe"], lay["nCpuMoe"])

    def test_catalog_moe_offload_uses_catalog_expert_facts(self):
        c = {"backend": "managed", "model": "qwen3-30b-a3b", "ctx": 32, "parallel": 1, "vision": False, "quant": "Q8_0"}
        lay = setup_plan.fit_layout(RTX, c, CATALOG, quant="Q8_0", with_images=False)
        self.assertEqual(lay["mode"], "offload")
        plan = setup_plan.build_plan(RTX, c, CATALOG)
        run = next(a for a in plan["actions"] if a["kind"] == "write_config")["params"]["llama_run"]
        self.assertEqual(run["n_cpu_moe"], lay["nCpuMoe"])
        self.assertTrue(0 < run["n_cpu_moe"] < 48)

    def test_llama_run_ctx_is_per_chat_times_chats(self):
        c = {"backend": "managed", "model": "qwen3-8b", "ctx": 32, "parallel": 2, "vision": False, "quant": "Q4_K_M"}
        plan = setup_plan.build_plan(MAC, c, CATALOG)
        run = next(a for a in plan["actions"] if a["kind"] == "write_config")["params"]["llama_run"]
        self.assertEqual((run["ctx"], run["parallel"]), (65536, 2))

    def test_catalog_kv_is_exact_f16(self):
        by = {m["id"]: m for m in CATALOG["chat_models"]}
        self.assertEqual(by["qwen3-8b"]["kvKB"], 144)
        self.assertEqual(by["qwen3-8b"]["kv"]["kvBytesPerToken"], 36 * 8 * 256 * 2)
        self.assertEqual(by["gemma3-27b"]["kv"]["swaWindow"], 1024)
        for m in CATALOG["chat_models"]:
            self.assertAlmostEqual(m["kvKB"], m["kv"]["kvBytesPerToken"] / 1024)

    def test_fit_context_steps_down_instead_of_overcommitting(self):
        small = {"accel": "mac", "osKind": "mac", "pools": [{"id": "main", "label": "U", "gb": 16.0, "sys": 3.5}]}
        c = {"backend": "managed", "model": "qwen3-8b", "ctx": 128, "parallel": 2, "vision": False}
        out = setup_plan.fit_context(small, c, CATALOG)
        self.assertLess((out["ctx"], out["parallel"]), (128, 2))
        q = setup_plan.recommend_quant(small, out, CATALOG)
        self.assertIn(q, ["Q8_0", "Q6_K", "Q5_K_M", "Q4_K_M"])
        self.assertIn(setup_plan.fit_of_quant(small, out, CATALOG, q), ("ok", "offload"))
        # a roomy machine keeps the default
        self.assertEqual(setup_plan.fit_context(MAC, dict(c, ctx=32), CATALOG)["ctx"], 32)
        # other backends are untouched
        self.assertEqual(setup_plan.fit_context(small, dict(c, backend="ollama"), CATALOG)["ctx"], 128)

    def test_express_never_overcommits_on_macs(self):
        import hwprobe
        for gb in (16, 24, 32, 64):
            p = {"accel": "mac", "osKind": "mac", "has": {}, "details": {}, "disk": 500,
                 "pools": [{"id": "main", "label": "U", "gb": float(gb), "sys": round(min(8.0, max(3.5, gb * 0.14)), 1)}]}
            p["defaults"] = hwprobe.recommend_defaults(p, CATALOG)
            ex = setup_plan.express_choices(p, CATALOG)
            self.assertIn(setup_plan.fit_of_quant(p, ex, CATALOG, ex["quant"]), ("ok", "offload"), (gb, ex))


# ------------------------------------------------------------------ local GGUF reuse

def probe_with(local):
    return dict(MAC, localGguf=local)


class LocalReuseTests(unittest.TestCase):
    def model(self, mid="qwen3-8b"):
        return setup_plan._find_model(mid, {}, CATALOG)

    def test_missing_key_is_empty(self):
        self.assertIsNone(setup_plan.match_local_gguf(MAC, self.model(), "Q4_K_M"))
        self.assertEqual(setup_plan.local_gguf_entries({}), [])

    def test_match_by_repo_and_quant(self):
        e = {"path": "/hf/Qwen3-8B-Q4_K_M.gguf", "name": "Qwen3-8B-Q4_K_M", "file": "Qwen3-8B-Q4_K_M.gguf",
             "sizeBytes": 5_000_000_000, "source": "hf", "repo": "Qwen/Qwen3-8B-GGUF", "quant": "Q4_K_M", "isMmproj": False}
        m = setup_plan.match_local_gguf(probe_with([e]), self.model(), "Q4_K_M")
        self.assertEqual((m["path"], m["how"]), (e["path"], "repo"))
        self.assertIsNone(setup_plan.match_local_gguf(probe_with([e]), self.model(), "Q8_0"))
        self.assertIsNone(setup_plan.match_local_gguf(probe_with([e]), self.model("qwen3-4b"), "Q4_K_M"))

    def test_match_by_filename_for_custom(self):
        e = {"path": "/lms/x/M-Q4_K_M.gguf", "name": "M-Q4_K_M", "file": "M-Q4_K_M.gguf", "sizeBytes": int(4.68 * 1024 ** 3),
             "source": "lmstudio", "repo": "someone/else", "quant": "Q4_K_M", "isMmproj": False}
        model = setup_plan._find_model("custom", custom_choices(None), CATALOG)
        m = setup_plan.match_local_gguf(probe_with([e]), model, "Q4_K_M")
        self.assertEqual(m["how"], "file")
        # same name but a different size is a different file
        e2 = dict(e, sizeBytes=123)
        self.assertIsNone(setup_plan.match_local_gguf(probe_with([e2]), model, "Q4_K_M"))

    def test_ollama_name_match(self):
        e = {"path": "/o/blobs/sha256-abc", "name": "qwen3:8b", "file": "qwen3-8b.gguf", "sizeBytes": 5_200_000_000,
             "source": "ollama", "repo": "", "quant": "Q4_K_M", "isMmproj": False}
        m = setup_plan.match_local_gguf(probe_with([e]), self.model("qwen3-8b"), "Q4_K_M")
        self.assertEqual(m["how"], "ollama")
        # qwen3:4b must not match Qwen3-14B, nor qwen3:8b match Qwen3-4B
        e4 = dict(e, name="qwen3:4b", file="qwen3-4b.gguf")
        fake14 = {"repo": "Qwen/Qwen3-14B-GGUF", "files": {}}
        self.assertIsNone(setup_plan.match_local_gguf(probe_with([e4]), fake14, "Q4_K_M"))
        self.assertIsNone(setup_plan.match_local_gguf(probe_with([e]), self.model("qwen3-4b"), "Q4_K_M"))
        # unknown quant and unknown expected size: too risky
        self.assertIsNone(setup_plan.match_local_gguf(probe_with([dict(e, quant="")]), self.model("qwen3-8b"), "Q4_K_M"))

    def test_plan_uses_local_path_and_zero_download(self):
        e = {"path": "/hf/Qwen3-8B-Q4_K_M.gguf", "name": "Qwen3-8B-Q4_K_M", "file": "Qwen3-8B-Q4_K_M.gguf",
             "sizeBytes": 5_000_000_000, "source": "hf", "repo": "Qwen/Qwen3-8B-GGUF", "quant": "Q4_K_M", "isMmproj": False}
        c = {"backend": "managed", "model": "qwen3-8b", "quant": "Q4_K_M", "ctx": 32, "parallel": 1, "vision": False}
        plan = setup_plan.build_plan(probe_with([e]), c, CATALOG)
        act = next(a for a in plan["actions"] if a["id"] == "model")
        self.assertEqual(act["gb"], 0.0)
        self.assertEqual(act["params"]["local_path"], e["path"])
        self.assertIn("existing", act["what"])
        off = setup_plan.build_plan(probe_with([e]), dict(c, useLocal=False), CATALOG)
        act2 = next(a for a in off["actions"] if a["id"] == "model")
        self.assertNotIn("local_path", act2["params"])
        self.assertGreater(act2["gb"], 1)

    def test_recommend_prefers_fitting_quant_on_disk(self):
        e = {"path": "/hf/Qwen3-8B-Q5_K_M.gguf", "name": "Qwen3-8B-Q5_K_M", "file": "Qwen3-8B-Q5_K_M.gguf",
             "sizeBytes": 5_800_000_000, "source": "hf", "repo": "Qwen/Qwen3-8B-GGUF", "quant": "Q5_K_M", "isMmproj": False}
        c = {"backend": "managed", "model": "qwen3-8b", "ctx": 32, "parallel": 1, "vision": False}
        self.assertEqual(setup_plan.recommend_quant(MAC, c, CATALOG), "Q8_0")
        self.assertEqual(setup_plan.recommend_quant(probe_with([e]), c, CATALOG), "Q5_K_M")
        self.assertEqual(setup_plan.recommend_quant(probe_with([e]), dict(c, useLocal=False), CATALOG), "Q8_0")

    def test_local_only_custom_model(self):
        c = custom_choices(None, quant="Q4_K_S")
        c["customModel"].update({"repo": "", "localPath": "/o/blobs/sha256-x", "localBytes": 4_000_000_000, "localQuant": "Q4_K_S"})
        self.assertEqual(setup_plan.validate_choices(MAC, c, CATALOG), "")
        self.assertEqual(setup_plan.recommend_quant(MAC, dict(c, quant=None), CATALOG), "Q4_K_S")
        plan = setup_plan.build_plan(MAC, c, CATALOG)
        act = next(a for a in plan["actions"] if a["id"] == "model")
        self.assertEqual((act["gb"], act["params"]["local_path"]), (0.0, "/o/blobs/sha256-x"))

    def test_local_path_header_read(self):
        with tempfile.TemporaryDirectory() as d:
            base = os.path.join(d, "M-Q4_K_M")
            data = make_gguf(llama_like(vocab=3000))
            with open(base + "-00001-of-00002.gguf", "wb") as f:
                f.write(data)
            with open(base + "-00002-of-00002.gguf", "wb") as f:
                f.write(b"\0" * 1000)
            info = setup_apply.list_hf_repo_quants(base + "-00001-of-00002.gguf", CATALOG,
                                                   fetch_json=lambda *a, **k: self.fail("no network"))
            self.assertTrue(info["local"])
            self.assertEqual(info["gguf"]["kvKB"], 144.0)
            self.assertEqual(info["quants"]["Q4_K_M"]["bytes"], len(data) + 1000)
            # not a GGUF, relative path: not treated as local
            junk = os.path.join(d, "x.gguf")
            with open(junk, "wb") as f:
                f.write(b"nope")
            self.assertIsNone(setup_apply._local_gguf_info(junk, CATALOG))
            self.assertIsNone(setup_apply._local_gguf_info("owner/repo", CATALOG))
            self.assertIsNone(gh.read_local_facts(os.path.join(d, "missing.gguf")))

    def test_install_job_uses_local_file(self):
        with tempfile.TemporaryDirectory() as d:
            lp = os.path.join(d, "m.gguf")
            with open(lp, "wb") as f:
                f.write(b"GGUF" + b"\0" * 20)
            paths = setup_apply.default_paths(app_dir=os.path.join(d, "app"), config_dir=os.path.join(d, "cfg"), home=d)
            job = setup_apply.InstallJob({"actions": []}, MAC, CATALOG, paths=paths,
                                         downloader=lambda *a, **k: self.fail("should not download"))
            job._do_model_download(0, {"model_id": "m", "repo": "o/r", "quant": "Q4_K_M", "local_path": lp})
            self.assertEqual(job.state_ctx["model_path"], lp)
            job._do_mmproj_download(0, {"model_id": "m", "repo": "o/r", "local_path": lp})
            self.assertEqual(job.state_ctx["mmproj_path"], lp)
            with self.assertRaises(RuntimeError):
                job._do_model_download(0, {"model_id": "m", "repo": "", "quant": "Q4_K_M", "local_path": lp + ".gone"})


if __name__ == "__main__":
    unittest.main()
