"""Convert a PEFT LoRA adapter (adapter_model.safetensors) into the GGUF adapter llama-server loads.

llama.cpp's --lora / --lora-scaled take a GGUF file, but the public Qwen4 35B-A3B Unfiltered adapter
(OpenUncensored/Qwen4-35B-A3B-Uncensored-LoRA) is published only as PEFT safetensors. The setup wizard
converts it after downloading, with the standard library alone (no torch, numpy or gguf package).

The layout is the one llama.cpp reads for this model's adapter (architecture "qwen4exp"):

    PEFT name (…layers.N.<module>.lora_A/B.weight)    GGUF name (blk.N.<tensor>.weight.lora_a/b)
    linear_attn.out_proj                               ssm_out
    self_attn.o_proj                                   attn_output
    mlp.shared_expert.down_proj                        ffn_down_shexp
    mlp.experts (all experts fused)                    ffn_down_exps

A plain linear layer keeps its bytes (GGUF just lists the dimensions in the opposite order), with one
exception: the Gated DeltaNet output projection (ssm_out) takes its input columns in the order llama.cpp
stores the value heads, "tiled" instead of PEFT's "grouped" (head k*v_per_k+v moves to v*k_heads+k).
The fused experts hold one rank-r pair per expert: lora_A is stored as [experts*r, in] and needs no
change, while lora_B is stored as [out, r*experts] (column k*experts+e) and is rewritten as
[experts, out, r]. The output for OpenUncensored's Qwen4 35B-A3B adapter was checked byte for byte against
a GGUF adapter that llama-server already loads.
"""
import array
import json
import mmap
import os
import re
import struct
import sys

ALIGN = 32
GGUF_VERSION = 3
T_UINT32, T_FLOAT32, T_STRING = 4, 6, 8
TYPE_F32 = 0

_MODULES = (
    (re.compile(r"(?:^|\.)layers\.(\d+)\.linear_attn\.out_proj\.lora_([AB])\.weight$"), "ssm_out", False),
    (re.compile(r"(?:^|\.)layers\.(\d+)\.self_attn\.o_proj\.lora_([AB])\.weight$"), "attn_output", False),
    (re.compile(r"(?:^|\.)layers\.(\d+)\.mlp\.shared_expert\.down_proj\.lora_([AB])\.weight$"), "ffn_down_shexp", False),
    (re.compile(r"(?:^|\.)layers\.(\d+)\.mlp\.experts\.lora_([AB])\.weight$"), "ffn_down_exps", True),
)
_BYTES = {"F32": 4, "BF16": 2, "F16": 2}


class ConvertError(ValueError):
    """The adapter is not one this converter knows how to write."""


def _gguf_name(key):
    for pat, tensor, fused in _MODULES:
        m = pat.search(key)
        if m:
            return f"blk.{int(m.group(1))}.{tensor}.weight.lora_{m.group(2).lower()}", fused
    raise ConvertError(f"unsupported adapter tensor {key!r}")


def _read_header(buf):
    n = struct.unpack_from("<Q", buf, 0)[0]
    if n > 100 * 1024 * 1024:
        raise ConvertError("not a safetensors file")
    try:
        header = json.loads(bytes(buf[8:8 + n]))
    except ValueError as e:
        raise ConvertError("not a safetensors file") from e
    header.pop("__metadata__", None)
    return header, 8 + n


def _f32(raw, dtype):
    """The tensor's bytes as an array('f') in host byte order."""
    out = array.array("f")
    if dtype == "F32":
        out.frombytes(raw)
        if sys.byteorder == "big":
            out.byteswap()
    elif dtype == "BF16":
        half = array.array("H")
        half.frombytes(raw)
        if sys.byteorder == "big":
            half.byteswap()
        bits = array.array("I", (h << 16 for h in half))
        out.frombytes(bits.tobytes())
    else:  # F16
        n = len(raw) // 2
        out.extend(struct.unpack(f"<{n}e", raw))
    return out


def _expert_b(b, out_dim, experts, rank):
    """lora_B [out, r*experts] (column k*experts+e) -> [experts, out, r] as one flat array."""
    res = array.array("f", bytes(4 * len(b)))
    width = experts * rank
    for e in range(experts):
        base = e * out_dim * rank
        for k in range(rank):
            res[base + k:base + out_dim * rank:rank] = b[k * experts + e::width]
    return res


def _tile_heads(a, rows, cols, k_heads, v_heads, head_dim):
    """Reorder the value heads along the columns of each row from grouped (k*v_per_k+v) to tiled (v*k_heads+k)."""
    if k_heads < 1 or v_heads % k_heads or cols != v_heads * head_dim:
        raise ConvertError(f"ssm_out has {cols} input columns, not {v_heads} heads of {head_dim}")
    per_k = v_heads // k_heads
    res = array.array("f", bytes(4 * len(a)))
    for r in range(rows):
        row = r * cols
        for k in range(k_heads):
            for v in range(per_k):
                src = row + (k * per_k + v) * head_dim
                dst = row + (v * k_heads + k) * head_dim
                res[dst:dst + head_dim] = a[src:src + head_dim]
    return res


def _kv(key, kind, value):
    k = key.encode("utf-8")
    out = struct.pack("<Q", len(k)) + k + struct.pack("<I", kind)
    if kind == T_STRING:
        v = value.encode("utf-8")
        return out + struct.pack("<Q", len(v)) + v
    return out + struct.pack("<I" if kind == T_UINT32 else "<f", value)


def _pad(n):
    return (-n) % ALIGN


def convert(src, dst, *, alpha, rank, meta):
    """Write the GGUF adapter `dst` for the PEFT adapter file `src`.

    alpha and rank come from the adapter's adapter_config.json (lora_alpha, r); llama.cpp scales the
    update by alpha/rank. meta: the model facts GGUF records, {"architecture", "name", "finetune",
    "basename", "size_label"} (all but architecture optional), plus "ssm_heads": {"k_heads", "v_heads",
    "head_dim"} when the adapter touches a Gated DeltaNet output projection. Returns the number of
    tensors written."""
    rank = int(rank)
    if rank < 1:
        raise ConvertError("adapter rank must be at least 1")
    with open(src, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as buf:
        header, base = _read_header(buf)
        plan = []  # (gguf name, dims, key, dtype, fused, shape)
        for key in sorted(header):
            gname, fused = _gguf_name(key)
            info = header[key]
            dtype, shape = info["dtype"], info["shape"]
            if dtype not in _BYTES:
                raise ConvertError(f"unsupported adapter dtype {dtype} (F32, BF16 and F16 are handled)")
            if len(shape) != 2:
                raise ConvertError(f"{key} is not a matrix")
            if fused:
                if gname.endswith("lora_a"):
                    if shape[0] % rank:
                        raise ConvertError(f"{key}: {shape[0]} rows is not a multiple of rank {rank}")
                    dims = [shape[1], rank, shape[0] // rank]
                else:
                    if shape[1] % rank:
                        raise ConvertError(f"{key}: {shape[1]} columns is not a multiple of rank {rank}")
                    dims = [rank, shape[0], shape[1] // rank]
            else:
                dims = [shape[1], shape[0]]
            plan.append((gname, dims, key, dtype, fused, shape))
        if not plan:
            raise ConvertError("the adapter has no tensors")

        kv = [
            _kv("general.architecture", T_STRING, meta["architecture"]),
            _kv("general.type", T_STRING, "adapter"),
            _kv("adapter.type", T_STRING, "lora"),
        ]
        for field in ("name", "finetune", "basename", "size_label"):
            if meta.get(field):
                kv.append(_kv(f"general.{field}", T_STRING, str(meta[field])))
        kv.append(_kv("adapter.lora.alpha", T_FLOAT32, float(alpha)))
        kv.append(_kv("general.quantization_version", T_UINT32, 2))

        infos, offset = [], 0
        for gname, dims, _key, _dt, _fused, _shape in plan:
            nb = 4
            for d in dims:
                nb *= d
            n = gname.encode("utf-8")
            infos.append(struct.pack("<Q", len(n)) + n + struct.pack("<I", len(dims))
                         + struct.pack(f"<{len(dims)}Q", *dims) + struct.pack("<I", TYPE_F32)
                         + struct.pack("<Q", offset))
            offset += nb + _pad(nb)
        head = struct.pack("<4sIQQ", b"GGUF", GGUF_VERSION, len(plan), len(kv)) + b"".join(kv) + b"".join(infos)
        head += bytes(_pad(len(head)))

        tmp = dst + ".part"
        try:
            with open(tmp, "wb") as out:
                out.write(head)
                for gname, dims, key, dtype, fused, shape in plan:
                    info = header[key]
                    lo, hi = info["data_offsets"]
                    raw = bytes(buf[base + lo:base + hi])
                    if len(raw) != shape[0] * shape[1] * _BYTES[dtype]:
                        raise ConvertError(f"{key}: data does not match its shape")
                    data = _f32(raw, dtype)
                    if fused and gname.endswith("lora_b"):
                        data = _expert_b(data, shape[0], dims[2], rank)
                    elif ".ssm_out." in gname and gname.endswith("lora_a"):
                        h = meta.get("ssm_heads")
                        if not h:
                            raise ConvertError("the adapter has a Gated DeltaNet projection but no ssm_heads were given")
                        data = _tile_heads(data, shape[0], shape[1], h["k_heads"], h["v_heads"], h["head_dim"])
                    if sys.byteorder == "big":
                        data.byteswap()
                    blob = data.tobytes()
                    out.write(blob)
                    out.write(bytes(_pad(len(blob))))
            os.replace(tmp, dst)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    return len(plan)


def convert_peft_dir(model_file, config_file, dst, meta):
    """convert() with alpha and rank read from the adapter's adapter_config.json."""
    with open(config_file, encoding="utf-8") as f:
        cfg = json.load(f)
    if cfg.get("use_rslora") or cfg.get("use_dora"):
        raise ConvertError("DoRA / rank-stabilised adapters are not supported")
    return convert(model_file, dst, alpha=cfg.get("lora_alpha", cfg["r"]), rank=cfg["r"], meta=meta)
