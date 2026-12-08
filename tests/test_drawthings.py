"""The Draw Things engine: SDXL models rendered by draw-things-cli (one process per image), with ComfyUI as the
fallback. Run:  venv/bin/python -m unittest discover tests"""
import io
import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401  (first: a scratch config dir, never ~/.config/shiel)
from shiel.image import imagegen  # noqa: E402
from shiel.image.imagegen import ImageError  # noqa: E402
from PIL import Image  # noqa: E402

A = "a@example.com"
DT_CKPT = "waiillustrioussdxl_v170_f16.ckpt"

# A stand-in for draw-things-cli: prints the real CLI's progress lines, records its argv and the prompt files, and
# writes a PNG to -o. Without -o it does what the real one does in iTerm2: an inline "preview.png" after every step,
# then the finished PNG inline (multipart, as the real one sends large files). Like the real one it crashes while
# previewing if its tiny decoder isn't in its own folder. FAKE_MODE picks a failure, or "old" for a CLI without
# terminal images.
FAKE = r'''#!{python}
import base64, io, json, os, signal, sys, time
a = sys.argv[1:]
mode = os.environ.get("FAKE_MODE", "ok")
if "--help" in a:
    print("  --disable-preview  Disable live sampling preview during generation.")
    if mode != "old":
        print("  --terminal-image-protocol <terminal-image-protocol>")
    sys.exit(0)
def png(color, size):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()
def head(name, data):
    return "name=%s;size=%d;inline=1" % (base64.b64encode(name.encode()).decode(), len(data))
rec = {{"argv": a}}
for flag in ("--prompt-file", "--negative-prompt-file"):
    if flag in a:
        rec[flag] = open(a[a.index(flag) + 1]).read()
json.dump(rec, open(os.environ["FAKE_RECORD"], "w"))
steps = int(a[a.index("--steps") + 1])
print("Models directory: /x", flush=True)
print("\x1b[1A\x1b[KStarting... [ ] 0  %", flush=True)
if mode == "load_fail":
    print("Error: Model not found: nope.ckpt", file=sys.stderr, flush=True)
    sys.exit(1)
print("\x1b[1A\x1b[KProcessing... [ ] 4  %", flush=True)
for i in range(1, steps + 1):
    sys.stdout.write("\x1b[1A\x1b[KSampling... %d / %d [ ] 50 %%\n" % (i, steps))
    if "-o" not in a:
        if mode == "preview_crash" or not os.path.exists(os.path.join(os.path.dirname(sys.argv[0]), "sdxl_tae.zip")):
            sys.stdout.flush()
            os.kill(os.getpid(), signal.SIGTRAP)
        d = png("blue", (8, 8))
        sys.stdout.write("\r\x1b[2K\x1b]1337;File=%s:%s\x07\n\x1b[3A\r" % (head("preview.png", d), base64.b64encode(d).decode()))
    sys.stdout.flush()
    if mode == "hang" and i == 1:
        time.sleep(30)
    if mode == "sample_fail" and i == 2:
        print("Error: Metal out of memory", file=sys.stderr, flush=True)
        sys.exit(1)
print("\x1b[1A\x1b[KFinishing... [x] 96 %", flush=True)
if "-o" in a:
    out = a[a.index("-o") + 1]
    with open(out, "wb") as f:
        f.write(png("red", (64, 64)))
    print("Wrote: " + out, flush=True)
elif mode != "no_image":
    d = png("red", (64, 64))
    b = base64.b64encode(d).decode()
    sys.stdout.write("\x1b]1337;MultipartFile=%s\x07" % head("draw-things-cli-preview-X.png", d))
    for k in range(0, len(b), 32):
        sys.stdout.write("\x1b]1337;FilePart=%s\x07" % b[k:k + 32])
    sys.stdout.write("\x1b]1337;FileEnd\x07\n")
'''


# A stand-in for Draw Things' LoRAConverter: writes <name>_lora_f16.ckpt into -o and prints the spec JSON, like the
# real one (Apps/LoRAConverter/Converter.swift). FAKE_CONV=fail makes it fail.
FAKE_CONV = r'''#!{python}
import json, os, re, sys
a = sys.argv[1:]
arg = lambda f: a[a.index(f) + 1]
with open(os.environ["FAKE_CONV_RECORD"], "a") as f:
    f.write(json.dumps(a) + "\n")
if os.environ.get("FAKE_CONV") == "fail":
    print("Error: tensorNotFound", file=sys.stderr)
    sys.exit(1)
fn = re.sub(r"[^a-z0-9._]+", "_", arg("-n").lower()) + "_lora_f16.ckpt"
open(os.path.join(arg("-o"), fn), "wb").close()
print("progress 1.0")
print(json.dumps({{"name": arg("-n"), "file": fn, "version": arg("--version"), "t_i_embedding": False,
                  "text_embedding_length": 0, "is_lo_ha": False}}, indent=2))
'''


class DrawThings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = self.tmp.name
        self.dirs = {k: os.path.join(d, k) for k in ("checkpoints", "vae", "loras", "gallery", "dt")}
        for p in self.dirs.values():
            os.makedirs(p)
        # WAI on ComfyUI (the fallback) and in Draw Things' models folder
        with open(os.path.join(self.dirs["checkpoints"], "WAI-Nsfw-Illustrious-17.safetensors"), "wb") as f:
            hb = json.dumps({"conditioner.embedders.1.model.x": {"dtype": "F16", "shape": [1],
                                                                 "data_offsets": [0, 2]}}).encode()
            f.write(len(hb).to_bytes(8, "little") + hb + b"\0\0")
        open(os.path.join(self.dirs["vae"], "sdxl-vae-fp16-fix.safetensors"), "wb").close()
        open(os.path.join(self.dirs["dt"], DT_CKPT), "wb").close()
        self.decoders = os.path.join(d, "decoders")   # as in Draw Things.app's Resources
        os.makedirs(self.decoders)
        open(os.path.join(self.decoders, "sdxl_tae.zip"), "wb").close()
        self.cli = os.path.join(d, "draw-things-cli")
        with open(self.cli, "w") as f:
            f.write(FAKE.format(python=sys.executable))
        os.chmod(self.cli, os.stat(self.cli).st_mode | stat.S_IXUSR)
        self.record = os.path.join(d, "record.json")
        patches = [mock.patch.object(imagegen, "CKPT_DIR", self.dirs["checkpoints"]),
                   mock.patch.object(imagegen, "UNET_DIR", os.path.join(d, "none-unet")),
                   mock.patch.object(imagegen, "TE_DIR", os.path.join(d, "none-te")),
                   mock.patch.object(imagegen, "VAE_DIR", self.dirs["vae"]),
                   mock.patch.object(imagegen, "MLX_DIR", os.path.join(d, "none")),
                   mock.patch.object(imagegen, "LORA_DIR", self.dirs["loras"]),
                   mock.patch.object(imagegen, "GALLERY", self.dirs["gallery"]),
                   mock.patch.object(imagegen, "LORA_OWNERS", os.path.join(self.dirs["gallery"], "o.json")),
                   mock.patch.dict(imagegen.CFG, {"models": {}, "default_model": "wai-illustrious-17",
                                                  "drawthings": True, "drawthings_cli": self.cli,
                                                  "drawthings_models": self.dirs["dt"],
                                                  "drawthings_decoders": self.decoders,
                                                  "drawthings_lora_converter": os.path.join(d, "no-converter")}),
                   mock.patch.dict(os.environ, {"FAKE_RECORD": self.record, "FAKE_MODE": "ok"}),
                   mock.patch.object(imagegen, "sampler_options",
                                     return_value=(imagegen.FALLBACK_SAMPLERS, imagegen.FALLBACK_SCHEDULERS)),
                   mock.patch.object(imagegen, "free_gb", return_value=100),
                   mock.patch.object(imagegen, "_dt_no_preview", set())]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        imagegen._models_cache["at"] = 0
        self.addCleanup(lambda: imagegen._models_cache.update(at=0))
        svc = imagegen.Service.__new__(imagegen.Service)
        svc.cond, svc.version, svc.jobs, svc.current = threading.Condition(), 0, [], None
        svc.loaded, svc.loaded_model, svc.step_s = False, None, {}
        self.svc = svc

    def params(self, **kw):
        p = {"model": "wai-illustrious-17", "prompt": "1girl, solo", "negative": "lowres", "width": 1024,
             "height": 1024, "steps": 4, "cfg": 6.0, "sampler": "euler_ancestral", "scheduler": "normal",
             "seed": 7, "quality_tags": False, "sfw": False, "loras": []}
        p.update(kw)
        return imagegen.normalize(p, owner=A)

    def job(self, **kw):
        return imagegen.RenderJob(A, self.params(**kw), "image")

    def seen(self):
        with open(self.record) as f:
            return json.load(f)

    # -- choosing the engine
    def test_sampler_mapping(self):
        self.assertEqual(imagegen.dt_sampler("euler_ancestral", "normal"), 1)
        self.assertEqual(imagegen.dt_sampler("euler_ancestral", "karras"), 1)
        self.assertEqual(imagegen.dt_sampler("dpmpp_2m", "karras"), 0)
        self.assertEqual(imagegen.dt_sampler("dpmpp_sde", "karras"), 4)
        self.assertEqual(imagegen.dt_sampler("ddim", "normal"), 2)
        self.assertEqual(imagegen.dt_sampler("uni_pc", "normal"), 5)
        self.assertIsNone(imagegen.dt_sampler("dpmpp_2m", "normal"))   # no faithful match: ComfyUI renders it
        self.assertIsNone(imagegen.dt_sampler("heun", "normal"))

    def test_used_for_wai_when_cli_and_model_are_there(self):
        self.assertTrue(imagegen.use_drawthings(self.params()))
        m = imagegen.get_model("wai-illustrious-17")
        self.assertEqual(imagegen.public_model(m)["engine"], "drawthings")

    def test_comfy_when_draw_things_cannot_do_it(self):
        self.assertFalse(imagegen.use_drawthings(self.params(sampler="heun")))
        with mock.patch.dict(imagegen.CFG, {"drawthings": False}):
            self.assertFalse(imagegen.use_drawthings(self.params()))
        with mock.patch.dict(imagegen.CFG, {"drawthings_cli": os.path.join(self.tmp.name, "missing")}):
            self.assertFalse(imagegen.use_drawthings(self.params()))
            self.assertEqual(imagegen.public_model(imagegen.get_model("wai-illustrious-17"))["engine"], "comfy")
        os.remove(os.path.join(self.dirs["dt"], DT_CKPT))
        self.assertFalse(imagegen.use_drawthings(self.params()))

    def test_loras_go_to_comfy(self):
        name = "style.safetensors"
        open(os.path.join(self.dirs["loras"], name), "wb").close()
        with open(imagegen._lora_meta_path(name), "w") as f:
            json.dump({"title": "style", "base_model": "Illustrious"}, f)
        imagegen.claim_lora(A, name)
        self.assertFalse(imagegen.use_drawthings(self.params(loras=[{"name": "style", "weight": 0.8}])))

    def test_online_without_comfy(self):
        with mock.patch.object(imagegen, "engine_online", return_value=False):
            self.assertTrue(imagegen.model_online(imagegen.get_model("wai-illustrious-17")))
        with mock.patch.dict(imagegen.CFG, {"drawthings": False}), \
                mock.patch.object(imagegen, "engine_online", return_value=False):
            self.assertFalse(imagegen.model_online(imagegen.get_model("wai-illustrious-17")))

    # -- rendering
    def test_render_to_gallery(self):
        j = self.job(seed=2**32 + 5, negative="")
        self.svc._render(j)
        rec = self.seen()
        a = rec["argv"]
        self.assertEqual(a[0], "generate")
        for flag in ("--offline", "--no-download-missing"):
            self.assertIn(flag, a)
        self.assertEqual(a[a.index("--model") + 1], DT_CKPT)
        self.assertEqual(a[a.index("--models-dir") + 1], self.dirs["dt"])
        self.assertEqual([a[a.index(k) + 1] for k in ("--width", "--height", "--steps", "--cfg", "--seed")],
                         ["1024", "1024", "4", "6.0", "5"])          # seed wrapped to Draw Things' 32 bits
        self.assertEqual(json.loads(a[a.index("--config-json") + 1])["sampler"], 1)
        self.assertNotIn("--prompt", a)                               # prompts go through files, never argv
        self.assertEqual((rec["--prompt-file"], rec["--negative-prompt-file"]), ("1girl, solo", ""))
        self.assertEqual((j.step, j.image["w"]), (4, 64))
        self.assertIn("wai-illustrious-17@drawthings", self.svc.step_s)
        self.assertNotIn("wai-illustrious-17", self.svc.step_s)       # ComfyUI's estimate stays its own
        meta = imagegen.image_meta(A, j.image["id"])
        self.assertEqual((meta["model"], meta["engine"]), ("wai-illustrious-17", "drawthings"))
        self.assertFalse(self.svc.loaded)                             # nothing stays in memory after the process

    def test_a_preview_after_every_step(self):
        j = self.job()
        self.svc._render(j)
        a = self.seen()["argv"]
        self.assertEqual(a[a.index("--terminal-image-protocol") + 1], "iterm2")
        for flag in ("--disable-preview", "-o"):          # either one turns the CLI's live preview off
            self.assertNotIn(flag, a)
        self.assertEqual(j.preview_n, 4)
        shown = Image.open(io.BytesIO(j.preview))
        self.assertEqual((shown.format, shown.size), ("JPEG", (8, 8)))
        self.assertEqual(j.image["w"], 64)                # the finished picture, not the last preview

    def test_older_cli_renders_without_previews(self):
        os.environ["FAKE_MODE"] = "old"
        j = self.job()
        self.svc._render(j)
        a = self.seen()["argv"]
        self.assertIn("--disable-preview", a)
        self.assertIn("-o", a)
        self.assertEqual((j.preview_n, j.image["w"]), (0, 64))

    def test_without_the_decoders_it_renders_without_previews(self):
        os.remove(os.path.join(self.decoders, "sdxl_tae.zip"))
        j = self.job()
        self.svc._render(j)
        self.assertIn("--disable-preview", self.seen()["argv"])
        self.assertEqual((j.preview_n, j.image["w"]), (0, 64))

    def test_a_crashing_preview_is_rendered_again_without_one(self):
        os.environ["FAKE_MODE"] = "preview_crash"
        j = self.job()
        self.svc._render(j)
        self.assertIn("--disable-preview", self.seen()["argv"])
        self.assertEqual((j.step, j.preview_n, j.image["w"]), (4, 0, 64))
        self.assertEqual(len(imagegen._dt_no_preview), 1)       # the next one doesn't try again

    def test_no_finished_image_is_an_error(self):
        os.environ["FAKE_MODE"] = "no_image"
        with self.assertRaisesRegex(ImageError, "Draw Things failed"):
            self.svc._render(self.job())

    def test_comfy_holding_the_model_is_freed(self):
        self.svc.loaded, self.svc.loaded_model = True, "wai-illustrious-17"
        with mock.patch.object(imagegen, "comfy") as comfy:
            self.svc._render(self.job())
        comfy.assert_any_call("POST", "/free", {"unload_models": True, "free_memory": True}, timeout=10)
        self.assertEqual((self.svc.loaded, self.svc.loaded_model), (False, None))

    def test_load_failure_falls_back_to_comfy(self):
        os.environ["FAKE_MODE"] = "load_fail"
        with mock.patch.object(imagegen.Service, "_render_comfy") as comfy:
            self.svc._render(self.job())
        comfy.assert_called_once()

    def test_failure_while_sampling_is_an_error(self):
        os.environ["FAKE_MODE"] = "sample_fail"
        with mock.patch.object(imagegen.Service, "_render_comfy") as comfy:
            with self.assertRaisesRegex(ImageError, "memory"):
                self.svc._render(self.job())
        comfy.assert_not_called()

    def test_cancel_stops_the_process(self):
        os.environ["FAKE_MODE"] = "hang"
        j = self.job()
        t = threading.Thread(target=self.svc._render, args=(j,))
        t.start()
        for _ in range(200):
            if j.step >= 1:
                break
            threading.Event().wait(0.05)
        self.assertEqual(j.prompt_id, imagegen.DT_JOB)
        j.cancelled = True
        imagegen._drop_prompt(imagegen.DT_JOB)
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertIsNone(j.image)

    # -- Krea 2 Turbo: Draw Things with its recommended sampler, MLX as the fallback
    def install_krea(self, dt=True):
        d = os.path.join(self.tmp.name, "mlx", "krea2-turbo-q4")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "model.safetensors.index.json"), "w") as f:
            json.dump({"weight_map": {}}, f)
        if dt:
            open(os.path.join(self.dirs["dt"], "krea_2_turbo_i4x.ckpt"), "wb").close()
        imagegen._models_cache["at"] = 0

    def krea_params(self, **kw):
        p = dict(model="krea2-turbo", prompt="a fisherman on a dock", negative="", steps=8, cfg=1.0, sampler="er_sde")
        p.update(kw)
        return self.params(**p)

    def test_krea_uses_draw_things_recommended_sampler(self):
        with mock.patch.object(imagegen, "MLX_DIR", os.path.join(self.tmp.name, "mlx")):
            self.install_krea()
            for s in ("er_sde", "euler"):
                self.assertTrue(imagegen.use_drawthings(self.krea_params(sampler=s)))
            self.assertEqual(imagegen.public_model(imagegen.get_model("krea2-turbo"))["engine"], "drawthings")
            j = imagegen.RenderJob(A, self.krea_params(), "image")
            self.svc._render(j)
        a = self.seen()["argv"]
        self.assertEqual(a[a.index("--model") + 1], "krea_2_turbo_i4x.ckpt")
        self.assertNotIn("sampler", json.loads(a[a.index("--config-json") + 1]))
        self.assertEqual((j.step, j.engine), (8, "drawthings"))

    def test_krea_falls_back_to_mlx(self):
        with mock.patch.object(imagegen, "MLX_DIR", os.path.join(self.tmp.name, "mlx")):
            self.install_krea()
            name = "k.safetensors"
            open(os.path.join(self.dirs["loras"], name), "wb").close()
            with open(imagegen._lora_meta_path(name), "w") as f:
                json.dump({"title": "k", "base_model": "Krea 2"}, f)
            imagegen.claim_lora(A, name)
            with mock.patch.object(imagegen.Service, "_render_mlx") as mlx, \
                    mock.patch.object(imagegen.Service, "_render_comfy") as comfy:
                self.svc._render(imagegen.RenderJob(A, self.krea_params(loras=[{"name": "k", "weight": 0.7}]), "image"))
                os.environ["FAKE_MODE"] = "load_fail"
                self.svc._render(imagegen.RenderJob(A, self.krea_params(), "image"))
            self.assertEqual(mlx.call_count, 2)
            comfy.assert_not_called()

    def test_krea_without_draw_things_copy_stays_on_mlx(self):
        with mock.patch.object(imagegen, "MLX_DIR", os.path.join(self.tmp.name, "mlx")):
            self.install_krea(dt=False)
            self.assertFalse(imagegen.use_drawthings(self.krea_params()))
            self.assertEqual(imagegen.public_model(imagegen.get_model("krea2-turbo"))["engine"], "mlx")

    def test_krea_with_only_draw_things_copy_is_listed_without_loras(self):
        with mock.patch.object(imagegen, "MLX_DIR", os.path.join(self.tmp.name, "mlx")):
            open(os.path.join(self.dirs["dt"], "krea_2_turbo_i4x.ckpt"), "wb").close()
            imagegen._models_cache["at"] = 0
            m = imagegen.get_model("krea2-turbo")
            self.assertIsNotNone(m)
            self.assertIsNone(m["loras"])
            self.assertEqual(imagegen.public_model(m)["lora_family"], None)
            self.assertTrue(imagegen.use_drawthings(self.krea_params()))

    # -- FLUX.2 klein 9B: Draw Things for every sampler, MLX for LoRAs
    def klein_params(self, **kw):
        p = dict(model="flux2-klein-9b", prompt="a fox in a meadow", negative="", steps=4, cfg=1.0, sampler="euler")
        p.update(kw)
        return self.params(**p)

    def test_klein_renders_on_draw_things_with_any_sampler(self):
        with mock.patch.object(imagegen, "MLX_DIR", os.path.join(self.tmp.name, "mlx")):
            open(os.path.join(self.dirs["dt"], "flux_2_klein_9b_q6p.ckpt"), "wb").close()
            imagegen._models_cache["at"] = 0
            m = imagegen.get_model("flux2-klein-9b")
            self.assertIsNotNone(m)
            self.assertIsNone(m["loras"])   # no MLX folder here
            self.assertEqual(imagegen.public_model(m)["engine"], "drawthings")
            for s in ("euler", "dpmpp_2m", "euler_ancestral"):
                self.assertTrue(imagegen.use_drawthings(self.klein_params(sampler=s)))
            j = imagegen.RenderJob(A, self.klein_params(), "image")
            self.svc._render(j)
        a = self.seen()["argv"]
        self.assertEqual(a[a.index("--model") + 1], "flux_2_klein_9b_q6p.ckpt")
        self.assertNotIn("sampler", json.loads(a[a.index("--config-json") + 1]))
        self.assertEqual((j.step, j.engine), (4, "drawthings"))

    def test_klein_keeps_loras_with_its_mlx_folder(self):
        with mock.patch.object(imagegen, "MLX_DIR", os.path.join(self.tmp.name, "mlx")):
            os.makedirs(os.path.join(self.tmp.name, "mlx", "flux2-klein-9b-8bit", "transformer"))
            open(os.path.join(self.dirs["dt"], "flux_2_klein_9b_q6p.ckpt"), "wb").close()
            imagegen._models_cache["at"] = 0
            self.assertEqual(imagegen.get_model("flux2-klein-9b")["loras"], "flux2-klein-9b")
            name = "k.safetensors"
            open(os.path.join(self.dirs["loras"], name), "wb").close()
            with open(imagegen._lora_meta_path(name), "w") as f:
                json.dump({"title": "k", "base_model": "Flux.2 Klein 9B"}, f)
            imagegen.claim_lora(A, name)
            self.assertFalse(imagegen.use_drawthings(self.klein_params(loras=[{"name": "k", "weight": 0.7}])))

    # -- LoRAs converted to Draw Things' format
    def converter(self):
        path = os.path.join(self.tmp.name, "LoRAConverter")
        with open(path, "w") as f:
            f.write(FAKE_CONV.format(python=sys.executable))
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        self.conv_record = os.path.join(self.tmp.name, "conv.jsonl")
        for p in (mock.patch.dict(imagegen.CFG, {"drawthings_lora_converter": path}),
                  mock.patch.dict(os.environ, {"FAKE_CONV_RECORD": self.conv_record}),
                  mock.patch.dict(imagegen._dtl, {"failed": {}, "busy": None})):
            p.start()
            self.addCleanup(p.stop)
        return path

    def add_lora(self, name, base):
        open(os.path.join(self.dirs["loras"], name), "wb").close()
        with open(imagegen._lora_meta_path(name), "w") as f:
            json.dump({"title": name, "base_model": base}, f)
        imagegen.claim_lora(A, name)

    def test_lora_converted_registered_and_rendered_on_draw_things(self):
        self.converter()
        with open(os.path.join(self.dirs["dt"], "custom_lora.json"), "w") as f:   # the app's own entries stay
            json.dump([{"file": "app_lora_f16.ckpt", "name": "app", "version": "sdxl_base_v0.9"}], f)
        self.add_lora("Ink Style.safetensors", "Illustrious")
        self.assertEqual(imagegen.dt_lora_state("Ink Style.safetensors"), "queued")
        self.assertEqual(imagegen.dt_convert_pending(), 1)
        fn = imagegen.dt_lora_file("Ink Style.safetensors")
        self.assertEqual(fn, "shiel_ink_style_lora_f16.ckpt")
        with open(self.conv_record) as f:
            argv = json.loads(f.readline())
        self.assertEqual(argv[argv.index("--version") + 1], "sdxl_base_v0.9")
        with open(os.path.join(self.dirs["dt"], "custom_lora.json")) as f:
            self.assertEqual([x["file"] for x in json.load(f)], ["app_lora_f16.ckpt", fn])
        self.assertEqual(imagegen.list_loras(A)[0]["drawthings"], "ready")
        self.assertEqual(imagegen.dt_convert_pending(), 0)   # done once
        p = self.params(loras=[{"name": "Ink Style", "weight": 0.6}])
        self.assertTrue(imagegen.use_drawthings(p))
        with mock.patch.object(imagegen.Service, "_render_comfy") as comfy:
            self.svc._render(imagegen.RenderJob(A, p, "image"))
        comfy.assert_not_called()
        a = self.seen()["argv"]
        self.assertEqual(json.loads(a[a.index("--config-json") + 1])["loras"], [{"file": fn, "weight": 0.6}])

    def test_lora_versions_by_family_and_unsupported_skipped(self):
        self.converter()
        self.add_lora("k.safetensors", "Flux.2 Klein 9B")
        self.add_lora("r.safetensors", "Krea 2")
        self.add_lora("x.safetensors", "Wan Video")   # no family here
        self.assertEqual(imagegen.dt_convert_pending(), 2)
        with open(self.conv_record) as f:
            versions = sorted(json.loads(x)[json.loads(x).index("--version") + 1] for x in f)
        self.assertEqual(versions, ["flux2_9b", "krea_2"])

    def test_failed_conversion_is_remembered_and_job_falls_back(self):
        self.converter()
        self.add_lora("bad.safetensors", "Illustrious")
        with mock.patch.dict(os.environ, {"FAKE_CONV": "fail"}):
            self.assertEqual(imagegen.dt_convert_pending(), 0)
            self.assertEqual(imagegen.dt_convert_pending(), 0)
        with open(self.conv_record) as f:
            self.assertEqual(len(f.readlines()), 1)   # not retried in a loop
        self.assertEqual(imagegen.dt_lora_state("bad.safetensors"), "failed")
        self.assertIn("tensorNotFound", imagegen._dtl["failed"]["bad.safetensors"])
        self.assertFalse(imagegen.use_drawthings(self.params(loras=[{"name": "bad", "weight": 1.0}])))

    def test_deleting_a_lora_removes_its_copy(self):
        self.converter()
        self.add_lora("k.safetensors", "Illustrious")
        imagegen.dt_convert_pending()
        fn = imagegen.dt_lora_file("k.safetensors")
        imagegen.delete_lora(A, "k.safetensors")
        self.assertFalse(os.path.exists(os.path.join(self.dirs["dt"], fn)))
        with open(os.path.join(self.dirs["dt"], "custom_lora.json")) as f:
            self.assertEqual(json.load(f), [])

    def test_draw_things_only_model_keeps_loras_with_converter(self):
        with mock.patch.object(imagegen, "MLX_DIR", os.path.join(self.tmp.name, "mlx")):
            open(os.path.join(self.dirs["dt"], "krea_2_turbo_i4x.ckpt"), "wb").close()
            imagegen._models_cache["at"] = 0
            self.assertIsNone(imagegen.get_model("krea2-turbo")["loras"])
            self.converter()
            imagegen._models_cache["at"] = 0
            self.assertEqual(imagegen.get_model("krea2-turbo")["loras"], "krea2")
            self.add_lora("r.safetensors", "Krea 2")
            p = self.krea_params(loras=[{"name": "r", "weight": 0.8}])
            with self.assertRaisesRegex(ImageError, "isn't converted"):   # copy not made yet, no MLX here
                self.svc._render(imagegen.RenderJob(A, p, "image"))
            imagegen.dt_convert_pending()
            self.svc._render(imagegen.RenderJob(A, p, "image"))
        a = self.seen()["argv"]
        self.assertEqual(a[a.index("--model") + 1], "krea_2_turbo_i4x.ckpt")

    def test_warm_does_not_load_comfy(self):
        with mock.patch.object(imagegen, "comfy") as comfy, mock.patch.object(imagegen.threading, "Thread") as th:
            self.svc.last_activity = 0
            self.assertFalse(self.svc.warm("wai-illustrious-17"))
        th.assert_not_called()
        comfy.assert_not_called()


if __name__ == "__main__":
    unittest.main()
