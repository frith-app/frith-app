"""MLX image engine: FLUX.2 [klein] 9B through mflux, for the web UI's image queue.

Runs in its own venv (~/ComfyUI-Installs/mlx-engine/venv: mlx + mflux), launchd local.mlx.engine, 127.0.0.1:8190.
imagegen.py sends it FLUX.2 jobs; ComfyUI keeps the SDXL / SD 1.5 checkpoints.

Why MLX and this memory plan (measured on the M1 Max 64 GB, next to llama-server's ~45-54 GB):
- ComfyUI/PyTorch runs this model at 12.2 s/step in fp16 but needs ~26 GB (transformer 17 GB + Qwen3-8B encoder 8 GB),
  which pushes Qwen out of memory and makes both crawl. fp8 storage computes in bf16 on MPS (19 s/step).
- mflux with the transformer requantized to 4 bits: 14 s/step, ~5 GB resident, same pictures as 8 bits.
- The 8-bit Qwen3 text encoder is loaded only to encode a prompt (lazily, from the memory-mapped files) and dropped
  right after; embeddings are cached per prompt, so re-rolls of the same prompt don't load it at all.

API (one job at a time; JSON in, NDJSON out):
  GET  /health                      {"ok", "loaded", "bits", "loras"}
  POST /generate {prompt, negative?, width, height, steps, guidance, seed, loras?: [{name, scale}]}
       -> lines: {"event":"phase","phase":"loading|encoding|sampling|decoding"}
                 {"event":"progress","step":n,"steps":N}   {"event":"preview","jpeg":<base64>}
                 {"event":"done","png":<base64>,"seconds":s} | {"event":"cancelled"} | {"event":"error","message":...}
  POST /cancel  stops the running job after the current step
  POST /warm    loads the transformer ahead of the first job
  POST /free    drops everything (the web UI calls it after a quiet spell, so Qwen keeps its memory)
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
from mflux.models.flux2.variants.txt2img.flux2_klein import Flux2Klein
from mflux.utils.exceptions import StopImageGenerationException

HOME = os.path.expanduser("~")
SHARED = os.environ.get("MLX_ENGINE_SHARED", os.path.join(HOME, "ComfyUI-Shared"))
MODEL = os.environ.get("MLX_ENGINE_MODEL", os.path.join(SHARED, "models", "mlx", "flux2-klein-9b-8bit"))
LORA_DIR = os.path.join(SHARED, "models", "loras")
BITS = int(os.environ.get("MLX_ENGINE_BITS", "4"))           # transformer bits (stored model is 8-bit)
PORT = int(os.environ.get("MLX_ENGINE_PORT", "8190"))
PREVIEW_PX = int(os.environ.get("MLX_ENGINE_PREVIEW", "512"))
CACHE_GB = float(os.environ.get("MLX_ENGINE_CACHE_GB", "2"))  # MLX keeps freed buffers up to this for reuse
LORA_NAME = re.compile(r"^[\w.+() -]{1,120}\.safetensors$")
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


class Cancelled(StopImageGenerationException):
    pass


class Steps:
    """mflux in-loop callback: progress, a preview from the x0 estimate, cancellation."""
    def __init__(self, engine):
        self.e = engine
        self.prev = None

    def call_before_loop(self, seed, prompt, latents, config, **_):
        self.prev = latents

    def call_in_loop(self, t, seed, prompt, latents, config, time_steps):
        mx.eval(latents)
        job = self.e.job
        if job is None:
            return
        if self.e.cancel.is_set():
            raise Cancelled("cancelled")
        n = config.num_inference_steps
        job["emit"]({"event": "progress", "step": t + 1, "steps": n})
        try:
            s = config.scheduler.sigmas
            x0 = latents
            if self.prev is not None and t + 1 < len(s) and float(s[t + 1]) > 0:
                v = (latents - self.prev) / (s[t + 1] - s[t])      # Euler: the model's velocity this step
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


class Engine:
    def __init__(self):
        self.lock = threading.Lock()          # one job (or load) at a time
        self.cancel = threading.Event()
        self.model = None
        self.loras = ()
        self.job = None
        self.embeds = collections.OrderedDict()   # (prompt) -> (embeds, ids); a few MB each
        mx.set_cache_limit(int(CACHE_GB * GB))

    # -- memory
    def _drop(self):
        self.model = None
        self.loras = ()
        gc.collect()
        mx.clear_cache()

    def free(self):
        with self.lock:
            self._drop()
            self.embeds.clear()
        log("freed")

    def _load(self, loras):
        key = tuple((l["path"], round(float(l["scale"]), 3)) for l in loras)
        if self.model is not None and key == self.loras:
            return False
        self._drop()
        t = time.time()
        m = Flux2Klein(model_path=MODEL, model_config=ModelConfig.flux2_klein_9b(),
                       lora_paths=[k[0] for k in key] or None, lora_scales=[k[1] for k in key] or None,
                       bake_lora=False)
        m.text_encoder = None                 # encoded separately, then dropped (see encode)
        n = requantize(m.transformer, BITS) if BITS != 8 else 0
        mx.eval(m.transformer.parameters(), m.vae.parameters())
        m.callbacks.register(Steps(self))
        self.model, self.loras = m, key
        gc.collect()
        mx.clear_cache()
        log(f"loaded in {time.time() - t:.1f}s ({n} layers -> {BITS}-bit, {len(key)} LoRAs), "
            f"active {mx.get_active_memory() / GB:.1f} GB")
        return True

    def warm(self):
        with self.lock:
            self._load(self.loras and [{"path": p, "scale": s} for p, s in self.loras] or [])

    def encode(self, prompt):
        """Prompt embeddings. Loads the text encoder for this alone (a throwaway model instance: its other weights
        are memory-mapped and never read), keeps the result, drops the encoder."""
        if prompt in self.embeds:
            self.embeds.move_to_end(prompt)
            return self.embeds[prompt]
        t = time.time()
        te = Flux2Klein(model_path=MODEL, model_config=ModelConfig.flux2_klein_9b())
        emb, ids, _, _ = te._encode_prompt_pair(prompt=prompt, negative_prompt=None, guidance=1.0)
        mx.eval(emb, ids)
        del te
        gc.collect()
        mx.clear_cache()
        self.embeds[prompt] = (emb, ids)
        while len(self.embeds) > 24:
            self.embeds.popitem(last=False)
        log(f"encoded in {time.time() - t:.1f}s")
        return emb, ids

    def preview(self, packed, h, w):
        lh, lw = h // 16, w // 16
        x = packed.reshape(packed.shape[0], lh, lw, packed.shape[-1]).transpose(0, 3, 1, 2)
        lat = self.model.vae.unpack_packed_latents(x)[0]           # 32 × H/8 × W/8
        img = np.einsum("chw,cr->hwr", np.array(lat.astype(mx.float32)), RGB) + RGB_BIAS
        img = np.clip((img + 1.0) * 127.5, 0, 255).astype(np.uint8)
        im = Image.fromarray(img).filter(ImageFilter.GaussianBlur(0.6))   # hides the 2×2 patch texture
        scale = PREVIEW_PX / max(im.width, im.height)
        im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)
        return base64.b64encode(buf.getvalue()).decode()

    # -- a job
    def generate(self, req, emit):
        prompt = str(req.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("empty prompt")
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
            if self.model is None or tuple((l["path"], round(l["scale"], 3)) for l in loras) != self.loras:
                emit({"event": "phase", "phase": "loading"})
            self._load(loras)
            emit({"event": "phase", "phase": "encoding"})
            pos = self.encode(prompt)
            neg = self.encode(str(req.get("negative") or " ")) if guidance > 1.0 else (None, None)
            if self.cancel.is_set():
                raise Cancelled("cancelled")
            m = self.model
            m._encode_prompt_pair = lambda prompt, negative_prompt, guidance: (pos[0], pos[1], neg[0], neg[1])
            emit({"event": "phase", "phase": "sampling"})
            self.job = {"emit": emit, "w": w, "h": h}
            try:
                out = m.generate_image(seed=int(req.get("seed", 0)) % (2**32), prompt=prompt,
                                       num_inference_steps=steps, width=w, height=h, guidance=guidance)
            finally:
                self.job = None
                mx.clear_cache()
            buf = io.BytesIO()
            out.image.save(buf, "PNG", compress_level=1)
            log(f"{w}x{h} {steps} steps in {time.time() - t0:.1f}s, peak {mx.get_peak_memory() / GB:.1f} GB")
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
            return self._json(200, {"ok": True, "loaded": ENGINE.model is not None, "bits": BITS,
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
            threading.Thread(target=ENGINE.warm, daemon=True).start()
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
    if not os.path.isdir(os.path.join(MODEL, "transformer")):
        sys.exit(f"no model at {MODEL}")
    log(f"MLX engine on 127.0.0.1:{PORT}, model {MODEL}, transformer {BITS}-bit")
    Server(("127.0.0.1", PORT), Handler).serve_forever()
