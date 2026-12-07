"""MLX image engine: FLUX.2 [klein] 9B and Krea 2 Turbo through mflux, for the web UI's image queue.

Runs in its own venv (~/ComfyUI-Installs/mlx-engine/venv: mlx + mflux), launchd local.mlx.engine, 127.0.0.1:8190.
shiel/image/imagegen.py sends it FLUX.2 and Krea 2 jobs; ComfyUI keeps the SDXL / SD 1.5 checkpoints. One model is in memory at
a time: a job for the other architecture (or another model folder) drops the current one first.

Why MLX and this memory plan (measured on the M1 Max 64 GB, next to llama-server's ~45-54 GB):
- ComfyUI/PyTorch runs this model at 12.2 s/step in fp16 but needs ~26 GB (transformer 17 GB + Qwen3-8B encoder 8 GB),
  which pushes the chat model out of memory and makes both crawl. fp8 storage computes in bf16 on MPS (19 s/step).
- mflux with the transformer requantized to 4 bits: 14 s/step, ~5 GB resident, same pictures as 8 bits.
- The 8-bit Qwen3 text encoder is loaded only to encode a prompt (lazily, from the memory-mapped files) and dropped
  right after; embeddings are cached per prompt, so re-rolls of the same prompt don't load it at all.
Krea 2 Turbo (12B single-stream MMDiT, Qwen3-VL-4B text encoder, Qwen-Image VAE) follows the same plan: the
mflux-community 4-bit save (transformer 7.2 GB resident, ~9 GB while sampling at 1024²), the Qwen3-VL text encoder
loaded on its own to encode a prompt (an 8-bit copy made once: embeddings at cosine 0.9998 of bf16), and the VAE
decoded in 256 px tiles (3.4 GB instead of 14.5 over the model, same picture). Measurements in
~/ComfyUI-Installs/README-qwen-image.md.

API (one job at a time; JSON in, NDJSON out):
  GET  /health                      {"ok", "loaded", "arch", "model", "bits", "loras"}
  POST /generate {arch?: "flux2"|"krea2", model?: <folder in models/mlx>, prompt, negative?, width, height, steps,
                  guidance, seed, sampler?: "er_sde"|"euler" (Krea 2), loras?: [{name, scale}]}
       -> lines: {"event":"phase","phase":"loading|encoding|sampling|decoding"}
                 {"event":"progress","step":n,"steps":N}   {"event":"preview","jpeg":<base64>}
                 {"event":"done","png":<base64>,"seconds":s} | {"event":"cancelled"} | {"event":"error","message":...}
  POST /cancel  stops the running job after the current step
  POST /warm {arch?, model?}  loads the transformer ahead of the first job
  POST /free    drops everything (the web UI calls it after a quiet spell, so the chat model keeps its memory)
"""
import base64
import collections
import gc
import io
import json
import os
import re
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import mlx.core as mx
import mlx.nn as nn
import numpy as np
from PIL import Image, ImageFilter

from mflux.models.common.config.model_config import ModelConfig
from mflux.models.common.tokenizer import TokenizerLoader
from mflux.models.common.vae.tiling_config import TilingConfig
from mflux.models.common.weights.loading.weight_applier import WeightApplier
from mlx.utils import tree_flatten
from mflux.models.flux2.variants.txt2img.flux2_klein import Flux2Klein
from mflux.models.krea2 import Krea2
from mflux.models.krea2.krea2_initializer import Krea2Initializer
from mflux.models.krea2.model.krea2_text_encoder.prompt_encoder import Krea2PromptEncoder
from mflux.models.krea2.model.krea2_text_encoder.text_encoder import Krea2TextEncoder
from mflux.models.krea2.weights.krea2_weight_definition import Krea2WeightDefinition
from mflux.models.qwen.model.qwen_vae.qwen_vae import QwenVAE
from mflux.models.krea2.model.krea2_transformer.transformer import Krea2Transformer
from mflux.utils.exceptions import StopImageGenerationException

HOME = os.path.expanduser("~")
SHARED = os.environ.get("MLX_ENGINE_SHARED", os.path.join(HOME, "ComfyUI-Shared"))
MLX_DIR = os.path.join(SHARED, "models", "mlx")
MODEL = os.environ.get("MLX_ENGINE_MODEL", os.path.join(MLX_DIR, "flux2-klein-9b-8bit"))   # FLUX.2 default
KREA_MODEL = os.environ.get("MLX_ENGINE_KREA_MODEL", os.path.join(MLX_DIR, "krea2-turbo-q4"))
LORA_DIR = os.path.join(SHARED, "models", "loras")
BITS = int(os.environ.get("MLX_ENGINE_BITS", "4"))           # FLUX.2 transformer bits (stored model is 8-bit)
KREA_TE_8BIT = "text_encoder_8bit"   # in the Krea 2 folder: made once by `mlx_engine.py --krea-te8 <folder>`
KREA_DECODE_TILE = int(os.environ.get("MLX_ENGINE_KREA_TILE", "256"))  # Qwen-Image VAE decode tile (px); 0 = whole
PORT = int(os.environ.get("MLX_ENGINE_PORT", "8190"))
PREVIEW_PX = int(os.environ.get("MLX_ENGINE_PREVIEW", "512"))
CACHE_GB = float(os.environ.get("MLX_ENGINE_CACHE_GB", "2"))  # MLX keeps freed buffers up to this for reuse
LORA_NAME = re.compile(r"^[\w.+() -]{1,120}\.safetensors$")
MODEL_DIR = re.compile(r"^[\w.+-]{1,80}$")
GB = 1 << 30

# FLUX.2 latent -> RGB (the 32-channel VAE latent), from ComfyUI's latent_formats.Flux2: a cheap preview per step.
RGB = np.array([
    [0.0058, 0.0113, 0.0073], [0.0495, 0.0443, 0.0836], [-0.0099, 0.0096, 0.0644], [0.2144, 0.3009, 0.3652],
    [0.0166, -0.0039, -0.0054], [0.0157, 0.0103, -0.0160], [-0.0398, 0.0902, -0.0235], [-0.0052, 0.0095, 0.0109],
    [-0.3527, -0.2712, -0.1666], [-0.0301, -0.0356, -0.0180], [-0.0107, 0.0078, 0.0013], [0.0746, 0.0090, -0.0941],
    [0.0156, 0.0169, 0.0070], [-0.0034, -0.0040, -0.0114], [0.0032, 0.0181, 0.0080], [-0.0939, -0.0008, 0.0186],
    [0.0018, 0.0043, 0.0104], [0.0284, 0.0056, -0.0127], [-0.0024, -0.0022, -0.0030], [0.1207, -0.0026, 0.0065],
    [0.0128, 0.0101, 0.0142], [0.0137, -0.0072, -0.0007], [0.0095, 0.0092, -0.0059], [0.0000, -0.0077, -0.0049],
    [-0.0465, -0.0204, -0.0312], [0.0095, 0.0012, -0.0066], [0.0290, -0.0034, 0.0025], [0.0220, 0.0169, -0.0048],
    [-0.0332, -0.0457, -0.0468], [-0.0085, 0.0389, 0.0609], [-0.0076, 0.0003, -0.0043], [-0.0111, -0.0460, -0.0614],
], dtype=np.float32)
RGB_BIAS = np.array([-0.0329, -0.0718, -0.0851], dtype=np.float32)
# Krea 2 / Qwen-Image VAE latent (16 channels, normalized) -> RGB, from ComfyUI's latent_formats.Wan21 (Krea2 uses it).
RGB_WAN = np.array([
    [-0.1299, -0.1692, 0.2932], [0.0671, 0.0406, 0.0442], [0.3568, 0.2548, 0.1747], [0.0372, 0.2344, 0.1420],
    [0.0313, 0.0189, -0.0328], [0.0296, -0.0956, -0.0665], [-0.3477, -0.4059, -0.2925], [0.0166, 0.1902, 0.1975],
    [-0.0412, 0.0267, -0.1364], [-0.1293, 0.0740, 0.1636], [0.0680, 0.3019, 0.1128], [0.0032, 0.0581, 0.0639],
    [-0.1251, 0.0927, 0.1699], [0.0060, -0.0633, 0.0005], [0.3477, 0.2275, 0.2950], [0.1984, 0.0913, 0.1861],
], dtype=np.float32)
RGB_WAN_BIAS = np.array([-0.1835, -0.0868, -0.3360], dtype=np.float32)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, file=sys.stderr, flush=True)


def requantize(module, bits, group=64):
    """Re-quantize every QuantizedLinear (the stored model is 8-bit) to `bits`, layer by layer."""
    n = 0
    for _, mod in module.named_modules():
        for key, child in list(mod.children().items()):
            if isinstance(child, nn.QuantizedLinear) and child.bits != bits:
                w = mx.dequantize(child.weight, child.scales, child.biases, child.group_size, child.bits)
                lin = nn.Linear(w.shape[1], w.shape[0], bias="bias" in child)
                lin.weight = w.astype(mx.bfloat16)
                if "bias" in child:
                    lin.bias = child.bias
                q = nn.QuantizedLinear.from_linear(lin, group, bits)
                mx.eval(q.parameters())
                setattr(mod, key, q)
                n += 1
    return n


def quantize_layers(module, bits, group=64):
    """Quantize a bf16 module's Linear layers one at a time, so the bf16 copy of a layer is gone before the next
    one is read (the whole module never sits in memory twice)."""
    n = 0
    for _, mod in module.named_modules():
        for key, child in list(mod.children().items()):
            if type(child) is nn.Linear and child.weight.shape[-1] % group == 0:
                q = nn.QuantizedLinear.from_linear(child, group, bits)
                mx.eval(q.parameters())
                setattr(mod, key, q)
                n += 1
            elif type(child) is nn.Linear:
                mx.eval(child.parameters())
    return n


class _only:
    """Load just some of Krea 2's components: the definition's other components are skipped (never read from disk)
    and their modules are not built. mflux has no switch for this, so it is patched for the duration of the load."""
    def __init__(self, *names):
        self.names = names

    def __enter__(self):
        names = self.names
        self._comps = Krea2WeightDefinition.get_components
        self._init = Krea2Initializer._init_models
        comps = self._comps
        Krea2WeightDefinition.get_components = staticmethod(lambda: [c for c in comps() if c.name in names])

        def init_models(model, model_config):
            model.vae = QwenVAE() if "vae" in names else None
            model.transformer = Krea2Transformer(**(model_config.transformer_overrides or {})) \
                if "transformer" in names else None
            model.text_encoder = Krea2TextEncoder() if "text_encoder" in names else None
        Krea2Initializer._init_models = staticmethod(init_models)

        def apply_weights(model, weights, quantize):
            model.bits = WeightApplier.apply_and_quantize(
                weights=weights, quantize_arg=quantize, weight_definition=Krea2WeightDefinition,
                models={n: getattr(model, n) for n in names})
        self._apply = Krea2Initializer._apply_weights
        Krea2Initializer._apply_weights = staticmethod(apply_weights)
        return self

    def __exit__(self, *a):
        Krea2WeightDefinition.get_components = self._comps
        Krea2Initializer._init_models = self._init
        Krea2Initializer._apply_weights = self._apply


class Cancelled(StopImageGenerationException):
    pass


class Steps:
    """mflux in-loop callback: progress, a preview from the x0 estimate, cancellation."""
    def __init__(self, engine):
        self.e = engine
        self.prev = None

    def call_before_loop(self, seed, prompt, latents, config, **_):
        self.prev = latents

    def call_in_loop(self, t, seed, prompt, latents, config, time_steps, denoised=None):
        mx.eval(latents)
        job = self.e.job
        if job is None:
            return
        if self.e.cancel.is_set():
            raise Cancelled("cancelled")
        n = config.num_inference_steps
        job["emit"]({"event": "progress", "step": t + 1, "steps": n})
        try:
            x0 = denoised                                          # Krea 2 hands over its x0 estimate
            if x0 is None:
                s = config.scheduler.sigmas
                x0 = latents
                if self.prev is not None and t + 1 < len(s) and float(s[t + 1]) > 0:
                    v = (latents - self.prev) / (s[t + 1] - s[t])  # Euler: the model's velocity this step
                    x0 = latents - s[t + 1] * v
            job["emit"]({"event": "preview", "jpeg": self.e.preview(x0, job["h"], job["w"])})
        except Cancelled:
            raise
        except Exception as e:  # noqa: BLE001  (a preview is never worth failing the image)
            log("preview failed:", e)
        self.prev = latents

    def call_after_loop(self, seed, prompt, latents, config):
        if self.e.job:
            self.e.job["emit"]({"event": "phase", "phase": "decoding"})


def _jpeg(img):
    im = Image.fromarray(np.clip((img + 1.0) * 127.5, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.6))
    scale = PREVIEW_PX / max(im.width, im.height)
    im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()


class Flux2Arch:
    name = "flux2"
    default = MODEL
    bits = BITS

    @staticmethod
    def load(path, key):
        m = Flux2Klein(model_path=path, model_config=ModelConfig.flux2_klein_9b(),
                       lora_paths=[k[0] for k in key] or None, lora_scales=[k[1] for k in key] or None,
                       bake_lora=False)
        m.text_encoder = None                 # encoded separately, then dropped (see Engine.encode)
        n = requantize(m.transformer, BITS) if BITS != 8 else 0
        mx.eval(m.transformer.parameters(), m.vae.parameters())
        return m, f"{n} layers -> {BITS}-bit"

    @staticmethod
    def encode(path, prompt):
        """A throwaway model instance for its text encoder: its other weights are memory-mapped and never read."""
        te = Flux2Klein(model_path=path, model_config=ModelConfig.flux2_klein_9b())
        emb, ids, _, _ = te._encode_prompt_pair(prompt=prompt, negative_prompt=None, guidance=1.0)
        mx.eval(emb, ids)
        return emb, ids

    @staticmethod
    def run(m, pos, neg, req, seed, steps, w, h, guidance):
        m._encode_prompt_pair = lambda prompt, negative_prompt, guidance: (pos[0], pos[1], neg[0], neg[1])
        return m.generate_image(seed=seed, prompt=req["prompt"], num_inference_steps=steps, width=w, height=h,
                                guidance=guidance)

    @staticmethod
    def preview(m, packed, h, w):
        lh, lw = h // 16, w // 16
        x = packed.reshape(packed.shape[0], lh, lw, packed.shape[-1]).transpose(0, 3, 1, 2)
        lat = m.vae.unpack_packed_latents(x)[0]                    # 32 × H/8 × W/8
        return _jpeg(np.einsum("chw,cr->hwr", np.array(lat.astype(mx.float32)), RGB) + RGB_BIAS)


class Krea2Arch:
    """Krea 2 Turbo: 8 steps at guidance 1 (no CFG pass), er_sde sampler. The transformer and VAE stay loaded;
    the Qwen3-VL text encoder is loaded alone to encode a prompt and dropped right after."""
    name = "krea2"
    default = KREA_MODEL
    bits = 4

    @staticmethod
    def load(path, key):
        with _only("vae", "transformer"):
            m = Krea2(model_path=path, model_config=ModelConfig.krea2(),
                      lora_paths=[k[0] for k in key] or None, lora_scales=[k[1] for k in key] or None,
                      bake_lora=False)
        if KREA_DECODE_TILE:     # the untiled decode of a 1024² image peaks at 14.5 GB over the model
            m.tiling_config = TilingConfig(vae_decode_tile_size=KREA_DECODE_TILE)
        mx.eval(m.transformer.parameters(), m.vae.parameters())
        return m, f"{m.bits}-bit as stored"

    @staticmethod
    def text_encoder(path):
        """(tokenizer, text encoder): the 8-bit copy when it has been made, else the stored bf16 one."""
        tok = TokenizerLoader.load_all(definitions=Krea2WeightDefinition.get_tokenizers(), model_path=path)["qwen3vl"]
        q8 = os.path.join(path, KREA_TE_8BIT, "model.safetensors")
        if not os.path.isfile(q8):
            with _only("text_encoder"):
                te = Krea2(model_path=path, model_config=ModelConfig.krea2())
            return tok, te.text_encoder
        weights = mx.load(q8)
        te = Krea2TextEncoder()
        nn.quantize(te, group_size=64, bits=8, class_predicate=lambda p, mod: f"{p}.scales" in weights)
        te.load_weights(list(weights.items()))
        mx.eval(te.parameters())
        return tok, te

    @staticmethod
    def encode(path, prompt):
        tok, te = Krea2Arch.text_encoder(path)
        emb = Krea2PromptEncoder.encode_prompt(prompt, tok, te)
        mx.eval(emb)
        return emb, None

    @staticmethod
    def make_te8(path):
        """Write the 8-bit text encoder copy (once per Krea 2 folder)."""
        with _only("text_encoder"):
            te = Krea2(model_path=path, model_config=ModelConfig.krea2()).text_encoder
        n = quantize_layers(te, 8)
        out = os.path.join(path, KREA_TE_8BIT)
        os.makedirs(out, exist_ok=True)
        tmp = os.path.join(out, "model.tmp.safetensors")
        mx.save_safetensors(tmp, dict(tree_flatten(te.parameters())), metadata={"bits": "8", "group_size": "64"})
        os.replace(tmp, os.path.join(out, "model.safetensors"))
        log(f"wrote {out} ({n} layers 8-bit)")

    @staticmethod
    def run(m, pos, neg, req, seed, steps, w, h, guidance):
        m._encode_prompts = lambda prompt, negative_prompt, guidance: (pos[0], neg[0])
        m.prompt_cache.clear()
        sampler = req.get("sampler") if req.get("sampler") in ("euler", "er_sde") else "er_sde"
        return m.generate_image(seed=seed, prompt=req["prompt"], num_inference_steps=steps, width=w, height=h,
                                guidance=guidance, scheduler=sampler)

    @staticmethod
    def preview(m, lat, h, w):
        x = lat[0] if lat.ndim == 4 else lat[0, :, 0]             # 16 × H/8 × W/8, normalized
        return _jpeg(np.einsum("chw,cr->hwr", np.array(x.astype(mx.float32)), RGB_WAN) + RGB_WAN_BIAS)


ARCHS = {a.name: a for a in (Flux2Arch, Krea2Arch)}


class Engine:
    def __init__(self):
        self.lock = threading.Lock()          # one job (or load) at a time
        self.cancel = threading.Event()
        self.model = None
        self.arch = None                      # the Arch class of the loaded model
        self.path = None
        self.loras = ()
        self.job = None
        self.embeds = collections.OrderedDict()   # (arch, path, prompt) -> (embeds, ids); a few MB each
        mx.set_cache_limit(int(CACHE_GB * GB))

    @staticmethod
    def resolve(req):
        """(Arch, model folder path) for a request; defaults to FLUX.2 klein as before."""
        arch = ARCHS.get(str(req.get("arch") or "flux2"))
        if arch is None:
            raise ValueError(f"unknown arch {req.get('arch')!r}")
        name = req.get("model")
        if name:
            if not MODEL_DIR.match(str(name)) or not os.path.isdir(os.path.join(MLX_DIR, name)):
                raise ValueError(f"no MLX model {name!r}")
            return arch, os.path.join(MLX_DIR, name)
        return arch, arch.default

    # -- memory
    def _drop(self):
        self.model = None
        self.arch = self.path = None
        self.loras = ()
        gc.collect()
        mx.clear_cache()

    def free(self):
        with self.lock:
            self._drop()
            self.embeds.clear()
        log("freed")

    def _load(self, arch, path, loras):
        key = tuple((l["path"], round(float(l["scale"]), 3)) for l in loras)
        if self.model is not None and (arch, path, key) == (self.arch, self.path, self.loras):
            return False
        self._drop()
        t = time.time()
        m, how = arch.load(path, key)
        m.callbacks.register(Steps(self))
        self.model, self.arch, self.path, self.loras = m, arch, path, key
        gc.collect()
        mx.clear_cache()
        log(f"loaded {arch.name} {os.path.basename(path)} in {time.time() - t:.1f}s ({how}, {len(key)} LoRAs), "
            f"active {mx.get_active_memory() / GB:.1f} GB")
        return True

    def warm(self, req=None):
        try:
            arch, path = self.resolve(req or {})
        except ValueError as e:
            log("warm:", e)
            return
        with self.lock:
            same = self.model is not None and (arch, path) == (self.arch, self.path)
            self._load(arch, path, [{"path": p, "scale": s} for p, s in self.loras] if same else [])

    def encode(self, prompt):
        """Prompt embeddings for the loaded model. The text encoder is loaded for this alone and dropped after;
        results are cached, so re-rolls of a prompt skip it."""
        k = (self.arch.name, self.path, prompt)
        if k in self.embeds:
            self.embeds.move_to_end(k)
            return self.embeds[k]
        t = time.time()
        out = self.arch.encode(self.path, prompt)
        gc.collect()
        mx.clear_cache()
        self.embeds[k] = out
        while len(self.embeds) > 24:
            self.embeds.popitem(last=False)
        log(f"encoded in {time.time() - t:.1f}s, peak so far {mx.get_peak_memory() / GB:.1f} GB")
        return out

    def preview(self, x0, h, w):
        return self.arch.preview(self.model, x0, h, w)

    # -- a job
    def generate(self, req, emit):
        prompt = str(req.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("empty prompt")
        arch, path = self.resolve(req)
        w, h = int(req["width"]), int(req["height"])
        if w % 16 or h % 16 or not (256 <= w <= 2048 and 256 <= h <= 2048):
            raise ValueError("width and height must be multiples of 16 between 256 and 2048")
        steps = max(1, min(50, int(req.get("steps", 4))))
        guidance = float(req.get("guidance", 1.0))
        loras = []
        for l in req.get("loras") or []:
            name = str(l.get("name") or "")
            if not LORA_NAME.match(name) or not os.path.isfile(os.path.join(LORA_DIR, name)):
                raise ValueError(f"no LoRA {name!r}")
            loras.append({"path": os.path.join(LORA_DIR, name), "scale": float(l.get("scale", 1.0))})
        with self.lock:
            self.cancel.clear()
            t0 = time.time()
            if self.model is None or (arch, path, tuple((l["path"], round(l["scale"], 3)) for l in loras)) != \
                    (self.arch, self.path, self.loras):
                emit({"event": "phase", "phase": "loading"})
            self._load(arch, path, loras)
            emit({"event": "phase", "phase": "encoding"})
            pos = self.encode(prompt)
            neg = self.encode(str(req.get("negative") or "").strip() or " ") if guidance > 1.0 else (None, None)
            if self.cancel.is_set():
                raise Cancelled("cancelled")
            emit({"event": "phase", "phase": "sampling"})
            self.job = {"emit": emit, "w": w, "h": h}
            try:
                out = arch.run(self.model, pos, neg, dict(req, prompt=prompt), int(req.get("seed", 0)) % (2**32),
                               steps, w, h, guidance)
            finally:
                self.job = None
                mx.clear_cache()
            buf = io.BytesIO()
            out.image.save(buf, "PNG", compress_level=1)
            log(f"{arch.name} {w}x{h} {steps} steps in {time.time() - t0:.1f}s, "
                f"peak {mx.get_peak_memory() / GB:.1f} GB")
            mx.reset_peak_memory()
            emit({"event": "done", "png": base64.b64encode(buf.getvalue()).decode(),
                  "seconds": round(time.time() - t0, 1)})


ENGINE = Engine()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def do_GET(self):
        if self.path == "/health":
            return self._json(200, {"ok": True, "loaded": ENGINE.model is not None,
                                    "arch": ENGINE.arch and ENGINE.arch.name,
                                    "model": ENGINE.path and os.path.basename(ENGINE.path),
                                    "bits": ENGINE.arch.bits if ENGINE.arch else BITS,
                                    "busy": ENGINE.lock.locked(), "loras": len(ENGINE.loras),
                                    "active_gb": round(mx.get_active_memory() / GB, 2)})
        self._json(404, {"error": "not found"})

    def do_POST(self):
        if self.path == "/cancel":
            ENGINE.cancel.set()
            return self._json(200, {"ok": True})
        if self.path == "/free":
            ENGINE.cancel.set()
            ENGINE.free()
            return self._json(200, {"ok": True})
        if self.path == "/warm":
            try:
                body = self._body()
            except ValueError:
                body = {}
            threading.Thread(target=ENGINE.warm, args=(body,), daemon=True).start()
            return self._json(200, {"ok": True})
        if self.path != "/generate":
            return self._json(404, {"error": "not found"})
        try:
            req = self._body()
        except ValueError:
            return self._json(400, {"error": "bad json"})
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        gone = threading.Event()

        def emit(ev):
            if gone.is_set():
                return
            try:
                self.wfile.write((json.dumps(ev) + "\n").encode())
                self.wfile.flush()
            except OSError:          # the web UI went away: stop the job rather than finish it for no one
                gone.set()
                ENGINE.cancel.set()

        try:
            ENGINE.generate(req, emit)
        except StopImageGenerationException:
            emit({"event": "cancelled"})
        except Exception as e:  # noqa: BLE001
            log("job failed:", traceback.format_exc())
            msg = str(e)
            if "memory" in msg.lower():
                msg = "ran out of memory"
            emit({"event": "error", "message": msg[:400]})


class Server(ThreadingHTTPServer):
    daemon_threads = True


if __name__ == "__main__":
    if sys.argv[1:2] == ["--krea-te8"]:
        Krea2Arch.make_te8(sys.argv[2] if len(sys.argv) > 2 else KREA_MODEL)
        sys.exit(0)
    have = [p for p in (MODEL, KREA_MODEL) if os.path.isdir(p)]
    if not have:
        sys.exit(f"no model at {MODEL} or {KREA_MODEL}")
    log(f"MLX engine on 127.0.0.1:{PORT}, models: {', '.join(map(os.path.basename, have))}; FLUX.2 {BITS}-bit")
    Server(("127.0.0.1", PORT), Handler).serve_forever()
