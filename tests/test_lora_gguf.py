"""lora_gguf: PEFT safetensors adapter -> the GGUF adapter llama-server loads.

The layout rules were checked against a GGUF adapter llama-server already loads, made from OpenUncensored's
Qwen4 35B-A3B adapter (byte-identical); these tests pin each rule on a tiny adapter built here.
"""
import array
import json
import os
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import lora_gguf  # noqa: E402

PFX = "base_model.model.model.language_model.layers."
META = {"architecture": "qwen4exp", "name": "Qwen/Qwen4-35B-A3B", "finetune": "Uncensored",
        "ssm_heads": {"k_heads": 2, "v_heads": 4, "head_dim": 2}}
RANK, EXPERTS, OUT, EIN, SIN = 2, 3, 4, 5, 8  # SIN = v_heads * head_dim


def seq(n, start=0.0):
    return [start + i for i in range(n)]


def write_safetensors(path, tensors, dtype="F32"):
    """tensors: {name: (shape, [floats])}; stored in sorted-name order like PEFT does."""
    header, blobs, off = {"__metadata__": {"format": "pt"}}, [], 0
    for name in sorted(tensors):
        shape, vals = tensors[name]
        if dtype == "F32":
            raw = array.array("f", vals).tobytes()
        else:  # BF16: the top half of the float32
            raw = b"".join(struct.pack("<f", v)[2:] for v in vals)
        header[name] = {"dtype": dtype, "shape": shape, "data_offsets": [off, off + len(raw)]}
        blobs.append(raw)
        off += len(raw)
    h = json.dumps(header).encode()
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", len(h)) + h + b"".join(blobs))


def adapter_tensors():
    t = {}
    # layer 8: Gated DeltaNet output projection, fused experts, shared expert; layer 11: attention
    t[PFX + "8.linear_attn.out_proj.lora_A.weight"] = ([RANK, SIN], seq(RANK * SIN, 100))
    t[PFX + "8.linear_attn.out_proj.lora_B.weight"] = ([OUT, RANK], seq(OUT * RANK, 200))
    t[PFX + "8.mlp.experts.lora_A.weight"] = ([EXPERTS * RANK, EIN], seq(EXPERTS * RANK * EIN, 300))
    t[PFX + "8.mlp.experts.lora_B.weight"] = ([OUT, RANK * EXPERTS], seq(OUT * RANK * EXPERTS, 400))
    t[PFX + "8.mlp.shared_expert.down_proj.lora_A.weight"] = ([RANK, EIN], seq(RANK * EIN, 500))
    t[PFX + "8.mlp.shared_expert.down_proj.lora_B.weight"] = ([OUT, RANK], seq(OUT * RANK, 600))
    t[PFX + "11.self_attn.o_proj.lora_A.weight"] = ([RANK, SIN], seq(RANK * SIN, 700))
    t[PFX + "11.self_attn.o_proj.lora_B.weight"] = ([OUT, RANK], seq(OUT * RANK, 800))
    return t


def read_gguf(path):
    """(kv dict, {tensor name: (dims, type, floats)}, tensor names in file order)"""
    d = open(path, "rb").read()
    magic, ver, nt, nkv = struct.unpack_from("<4sIQQ", d, 0)
    assert magic == b"GGUF" and ver == 3
    pos = 24

    def rs():
        nonlocal pos
        n = struct.unpack_from("<Q", d, pos)[0]
        pos += 8
        s = d[pos:pos + n].decode()
        pos += n
        return s

    kv = {}
    for _ in range(nkv):
        k = rs()
        t = struct.unpack_from("<I", d, pos)[0]
        pos += 4
        if t == 8:
            kv[k] = rs()
        elif t == 6:
            kv[k] = struct.unpack_from("<f", d, pos)[0]
            pos += 4
        else:
            kv[k] = struct.unpack_from("<I", d, pos)[0]
            pos += 4
    infos = []
    for _ in range(nt):
        n = rs()
        nd = struct.unpack_from("<I", d, pos)[0]
        pos += 4
        dims = struct.unpack_from("<" + "Q" * nd, d, pos)
        pos += 8 * nd
        ty, off = struct.unpack_from("<IQ", d, pos)
        pos += 12
        infos.append((n, dims, ty, off))
    start = pos + (-pos) % 32
    tensors = {}
    for n, dims, ty, off in infos:
        cnt = 1
        for x in dims:
            cnt *= x
        a = array.array("f")
        a.frombytes(d[start + off:start + off + 4 * cnt])
        tensors[n] = (tuple(dims), ty, list(a))
        assert off % 32 == 0
    return kv, tensors, [i[0] for i in infos]


class Convert(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.src = os.path.join(self.dir, "adapter_model.safetensors")
        self.dst = os.path.join(self.dir, "out.gguf")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_convert(self, tensors=None, dtype="F32", meta=META, alpha=2, rank=RANK):
        write_safetensors(self.src, tensors or adapter_tensors(), dtype)
        n = lora_gguf.convert(self.src, self.dst, alpha=alpha, rank=rank, meta=meta)
        return n, read_gguf(self.dst)

    def test_metadata(self):
        n, (kv, tensors, _) = self.run_convert()
        self.assertEqual(n, 8)
        self.assertEqual(kv["general.architecture"], "qwen4exp")
        self.assertEqual(kv["general.type"], "adapter")
        self.assertEqual(kv["adapter.type"], "lora")
        self.assertEqual(kv["general.name"], "Qwen/Qwen4-35B-A3B")
        self.assertEqual(kv["general.finetune"], "Uncensored")
        self.assertEqual(kv["adapter.lora.alpha"], 2.0)
        self.assertNotIn("general.basename", kv)

    def test_names_dims_and_order(self):
        _, (_, tensors, order) = self.run_convert()
        self.assertEqual(order, [  # PEFT's sorted tensor order, lora_A before lora_B
            "blk.11.attn_output.weight.lora_a", "blk.11.attn_output.weight.lora_b",
            "blk.8.ssm_out.weight.lora_a", "blk.8.ssm_out.weight.lora_b",
            "blk.8.ffn_down_exps.weight.lora_a", "blk.8.ffn_down_exps.weight.lora_b",
            "blk.8.ffn_down_shexp.weight.lora_a", "blk.8.ffn_down_shexp.weight.lora_b"])
        self.assertEqual(tensors["blk.11.attn_output.weight.lora_a"][0], (SIN, RANK))
        self.assertEqual(tensors["blk.11.attn_output.weight.lora_b"][0], (RANK, OUT))
        self.assertEqual(tensors["blk.8.ffn_down_shexp.weight.lora_a"][0], (EIN, RANK))
        self.assertEqual(tensors["blk.8.ffn_down_exps.weight.lora_a"][0], (EIN, RANK, EXPERTS))
        self.assertEqual(tensors["blk.8.ffn_down_exps.weight.lora_b"][0], (RANK, OUT, EXPERTS))
        for dims, ty, _ in tensors.values():
            self.assertEqual(ty, 0)

    def test_plain_layers_keep_their_bytes(self):
        t = adapter_tensors()
        _, (_, got, _) = self.run_convert(t)
        self.assertEqual(got["blk.11.attn_output.weight.lora_a"][2], t[PFX + "11.self_attn.o_proj.lora_A.weight"][1])
        self.assertEqual(got["blk.11.attn_output.weight.lora_b"][2], t[PFX + "11.self_attn.o_proj.lora_B.weight"][1])
        self.assertEqual(got["blk.8.ffn_down_shexp.weight.lora_b"][2],
                         t[PFX + "8.mlp.shared_expert.down_proj.lora_B.weight"][1])
        self.assertEqual(got["blk.8.ffn_down_exps.weight.lora_a"][2], t[PFX + "8.mlp.experts.lora_A.weight"][1])
        self.assertEqual(got["blk.8.ssm_out.weight.lora_b"][2], t[PFX + "8.linear_attn.out_proj.lora_B.weight"][1])

    def test_expert_b_is_rank_major_columns_to_expert_major(self):
        t = adapter_tensors()
        st = t[PFX + "8.mlp.experts.lora_B.weight"][1]  # [OUT, RANK*EXPERTS], column k*EXPERTS+e
        _, (_, got, _) = self.run_convert(t)
        out = got["blk.8.ffn_down_exps.weight.lora_b"][2]  # [EXPERTS][OUT][RANK]
        for e in range(EXPERTS):
            for o in range(OUT):
                for k in range(RANK):
                    self.assertEqual(out[(e * OUT + o) * RANK + k], st[o * RANK * EXPERTS + k * EXPERTS + e])

    def test_ssm_out_value_heads_grouped_to_tiled(self):
        t = adapter_tensors()
        st = t[PFX + "8.linear_attn.out_proj.lora_A.weight"][1]  # [RANK, 4 heads * 2]
        _, (_, got, _) = self.run_convert(t)
        out = got["blk.8.ssm_out.weight.lora_a"][2]
        K, V, HD = 2, 4, 2
        per_k = V // K
        for r in range(RANK):
            for k in range(K):
                for v in range(per_k):
                    for j in range(HD):
                        self.assertEqual(out[r * SIN + (v * K + k) * HD + j], st[r * SIN + (k * per_k + v) * HD + j])
        # the attention projection in the same file is not reordered
        self.assertEqual(got["blk.11.attn_output.weight.lora_a"][2], t[PFX + "11.self_attn.o_proj.lora_A.weight"][1])

    def test_ssm_out_needs_head_counts(self):
        with self.assertRaises(lora_gguf.ConvertError):
            self.run_convert(meta={"architecture": "qwen4exp"})
        with self.assertRaises(lora_gguf.ConvertError):  # 8 columns is not 5 heads of 2
            self.run_convert(meta={"architecture": "qwen4exp", "ssm_heads": {"k_heads": 1, "v_heads": 5, "head_dim": 2}})
        self.assertFalse(os.path.exists(self.dst))
        self.assertFalse(os.path.exists(self.dst + ".part"))

    def test_bf16_is_widened_to_f32(self):
        t = {PFX + "11.self_attn.o_proj.lora_A.weight": ([RANK, SIN], [1.0, 2.0, 0.5, -3.0] * 4),
             PFX + "11.self_attn.o_proj.lora_B.weight": ([OUT, RANK], [0.25] * 8)}
        _, (_, got, _) = self.run_convert(t, dtype="BF16")
        self.assertEqual(got["blk.11.attn_output.weight.lora_a"][2], [1.0, 2.0, 0.5, -3.0] * 4)

    def test_rejects_what_it_does_not_know(self):
        with self.assertRaises(lora_gguf.ConvertError):
            self.run_convert({PFX + "3.mlp.gate_proj.lora_A.weight": ([2, 2], [0.0] * 4)})
        with self.assertRaises(lora_gguf.ConvertError):
            self.run_convert({PFX + "11.self_attn.o_proj.lora_A.weight": ([2, 2], [0.0] * 4)}, dtype="F32", rank=0)
        with open(self.src, "wb") as f:
            f.write(b"not safetensors at all")
        with self.assertRaises(lora_gguf.ConvertError):
            lora_gguf.convert(self.src, self.dst, alpha=2, rank=2, meta=META)

    def test_config_supplies_alpha_and_rank(self):
        write_safetensors(self.src, adapter_tensors())
        cfg = os.path.join(self.dir, "adapter_config.json")
        with open(cfg, "w") as f:
            json.dump({"r": 2, "lora_alpha": 4}, f)
        lora_gguf.convert_peft_dir(self.src, cfg, self.dst, META)
        self.assertEqual(read_gguf(self.dst)[0]["adapter.lora.alpha"], 4.0)
        with open(cfg, "w") as f:
            json.dump({"r": 2, "lora_alpha": 2, "use_dora": True}, f)
        with self.assertRaises(lora_gguf.ConvertError):
            lora_gguf.convert_peft_dir(self.src, cfg, self.dst, META)


if __name__ == "__main__":
    unittest.main()
