# Running on Linux

The web UI was built on macOS. Linux x86-64 is the first other platform it targets: the unit tests run on
Ubuntu in CI, but the full setup below hasn't been run on real hardware yet. The code picks the right
paths and service manager by itself (`hostos.py`), so no Python edits are needed. What differs:

| Part | On macOS | On Linux |
|---|---|---|
| Services | launchd agents | systemd user units from `deploy/systemd/` ([below](#4-services-systemd)) |
| FLUX.2 klein, Krea 2 | `mlx_engine.py` (Apple Silicon only) | FLUX.2 klein through ComfyUI. Krea 2 needs new code ([below](#6-image-generation)). |
| Code mode | restarts `local.qwen4.code` with `launchctl` | restarts `qwen4-code` with `systemctl --user` ([below](#7-code-mode)) |
| Config dir | `~/.config/qwen4` | `$XDG_CONFIG_HOME/qwen4` (normally the same `~/.config/qwen4`) |

The example machine throughout is an Ubuntu 24.04 desktop with an i7-12700K, 32 GB RAM and a
Radeon AI PRO R9700 (RDNA4, gfx1201, 32 GB VRAM).

## 1. GPU drivers

The R9700 works with both of llama.cpp's AMD backends:

- **Vulkan** needs only Mesa's RADV driver, which Ubuntu ships. Check with `vulkaninfo --summary` from the
  `vulkan-tools` package.
- **ROCm** is AMD's compute stack. It's also what PyTorch and ComfyUI need. Install it from AMD's docs
  ([Radeon on ROCm](https://rocm.docs.amd.com/projects/radeon-ryzen/en/latest/)), checking the
  compatibility matrix for your Ubuntu release. Then add your user to the `render` and `video` groups and
  log in again.

You'll need ROCm anyway if you want image generation.

## 2. llama-server

Build llama.cpp with Vulkan, ROCm/HIP, or both, and compare with `llama-bench` on your model:

```bash
cmake -B build-vulkan -DGGML_VULKAN=ON && cmake --build build-vulkan -j --config Release
```

```bash
HIPCXX="$(hipconfig -l)/clang" HIP_PATH="$(hipconfig -R)" cmake -B build-rocm -DGGML_HIP=ON -DAMDGPU_TARGETS=gfx1201 && cmake --build build-rocm -j --config Release
```

Start with Vulkan. Community benchmarks on RDNA4 mostly find it faster than ROCm for token generation on
MoE models like this one. ROCm tends to win on dense models and some prompt processing, and one llama.cpp
issue reports slow prompt processing for recent Qwen MoE models on HIP. Numbers change from release to
release, so measure on your own build.

**Fitting the model.** The original Mac runs a 42 GB Q5 quant with a 512K context, and that won't fit here.
With 32 GB VRAM and 32 GB RAM, you have two options:

- **Keep everything on the GPU.** Pick a smaller quant whose files total about 22–24 GB. That leaves VRAM
  for the KV cache and, while it renders, an SDXL model ([section 6](#6-image-generation)).
- **Offload experts to the CPU.** Use a larger quant with `--n-cpu-moe N`, which keeps the expert weights of
  the first N layers in system RAM. Decode gets slower, and the 32 GB of RAM also has to hold the OS,
  ComfyUI's text encoders and the web UI.

Shrink the context to match, for example `-c 65536 -np 2`. Raise it for as long as `amd-smi` (or
`radeontop`) still shows free VRAM.

A starting command (adjust the paths):

```bash
mkdir -p ~/.config/qwen4 && openssl rand -hex 32 > ~/.config/qwen4/api-key && chmod 600 ~/.config/qwen4/api-key
```

```bash
~/llama.cpp/build-vulkan/bin/llama-server -m ~/models/model.gguf --mmproj ~/models/mmproj.gguf --alias qwen4-35b-a3b --jinja -fa on -ngl 999 -c 65536 -np 2 --host 127.0.0.1 --port 8080 --api-key-file ~/.config/qwen4/api-key
```

`--alias` is the name the web UI sends. To use another name, set it in `~/.config/qwen4/webui.json`, along
with the name the page shows:

```json
{"model_id": "my-model", "model_name": "My Model 32B"}
```

If you have an Unfiltered LoRA, add `--lora-scaled adapter.gguf:0`.

## 3. Web UI

The setup is the same as on macOS:

```bash
sudo apt install python3-venv git
```

```bash
git clone https://github.com/<you>/<your-fork>.git ~/.local/share/qwen4-webui && cd ~/.local/share/qwen4-webui && python3 -m venv venv && venv/bin/pip install -r requirements.txt
```

Ubuntu 24.04's Python is 3.12, which works. Run `venv/bin/python server.py` and open
<http://127.0.0.1:8090>.

## 4. Services (systemd)

User units replace the launchd agents. `deploy/systemd/` has one per service, written for the repo at
`~/.local/share/qwen4-webui`:

| Unit | Runs | Needs |
|---|---|---|
| `qwen4-server.service` | llama-server on :8080 | `~/.config/qwen4/llama-server.env` (copy `llama-server.env.example`) |
| `qwen4-webui.service` | `server.py` on :8090 | the venv from step 3 |
| `qwen4-apiproxy.service` | `api_proxy.py` on :8081 (optional) | `~/.config/qwen4/api-proxy.json` |
| `qwen4-code.service` | `qwen serve` on :4170 (optional) | Qwen Code ([section 7](#7-code-mode)) |
| `comfyui.service` | ComfyUI on :8188 (optional) | ComfyUI in `~/ComfyUI` with its own venv ([section 6](#6-image-generation)) |

Copy the units and the llama-server settings, then fill in the paths in `llama-server.env`:

```bash
mkdir -p ~/.config/systemd/user && cp ~/.local/share/qwen4-webui/deploy/systemd/*.service ~/.config/systemd/user/
```

```bash
cp ~/.local/share/qwen4-webui/deploy/systemd/llama-server.env.example ~/.config/qwen4/llama-server.env
```

Then enable the ones you use, and let them run without anyone logged in:

```bash
systemctl --user daemon-reload && systemctl --user enable --now qwen4-server qwen4-webui
```

```bash
sudo loginctl enable-linger $USER
```

Logs go to the journal, so there's no `~/Library/Logs`:

```bash
journalctl --user -u qwen4-webui -f
```

Restarting a service: `systemctl --user restart qwen4-webui`.

## 5. Web search, API proxy, Cloudflare

These work the same as on macOS.

- **SearXNG** runs well in Docker on port 8888, with `formats: [html, json]` in its settings.
- **The API proxy** needs `~/.config/qwen4/api-proxy.json` (the example is at the top of `api_proxy.py`).
- **Cloudflare:** install `cloudflared` from Cloudflare's apt repository. `cloudflared service install`
  sets it up as a system service.

## 6. Image generation

There's one GPU, so the LLM and the image model share 32 GB of VRAM. llama-server keeps its memory the
whole time. The web UI unloads image models after `idle_free_minutes`, but only that frees VRAM. Plan for
the LLM plus one image model fitting together.

**ComfyUI on ROCm.** Follow AMD's guide for RDNA4
([ComfyUI on Radeon RX 9000](https://rocm.blogs.amd.com/artificial-intelligence/comfyui-radeon-9000/README.html),
or the [ROCm ComfyUI docs](https://rocm.docs.amd.com/projects/comfyui/en/latest/)): a venv, PyTorch built
for ROCm, then ComfyUI's requirements. Run it on `127.0.0.1:8188`, and point its
`extra_model_paths.yaml` at the shared models folder (`~/ComfyUI-Shared/models`, see the README).

**SDXL / SD 1.5** use the ComfyUI path that macOS uses too, so they need no changes. An SDXL checkpoint
needs about 7–9 GB of VRAM while it renders.

**FLUX.2 klein 9B.** `imagegen.py` still has a ComfyUI workflow for it (`_flux2_workflow`). It just isn't
the default. To switch the built-in entry to ComfyUI, add this to `~/.config/qwen4/imagegen.json`:

```json
{
  "models": {
    "flux2-klein-9b": {
      "engine": "comfy",
      "family": "FLUX.2 [klein] 9B · ComfyUI",
      "files": {"unet": "<klein 9B diffusion model>.safetensors",
                "clip": "<Qwen3-8B text encoder>.safetensors",
                "vae": "<FLUX.2 VAE>.safetensors"}
    }
  }
}
```

The files go in `models/diffusion_models`, `models/text_encoders` and `models/vae`. Use an fp8
transformer if VRAM is tight; ComfyUI offloads the text encoder to system RAM between prompts. The full
model needs ~26 GB in fp16, so it only fits next to a small LLM. Expect to unload the LLM or use
`--n-cpu-moe` while rendering. FLUX.2 [klein] 9B is under a non-commercial license.

**Krea 2 Turbo** only runs on the MLX engine (`workflow()` refuses it for ComfyUI). It stays hidden while its
model folder is missing, so it does no harm. Running it on Linux needs a new ComfyUI workflow or engine
in `imagegen.py`.

`mlx_engine.py` and its `MLX_ENGINE_*` settings don't apply on Linux. Leave the MLX engine out.

## 7. Code mode

Qwen Code runs on Linux. Install Node.js 20+, then Qwen Code into its own folder:

```bash
npm install --prefix ~/.local/share/qwen-code @qwen-code/qwen-code
```

Make the daemon's token and start the unit. `deploy/qwen4-code.sh` (what `qwen4-code.service` runs) reads
`~/.config/qwen-code/projects.json` and passes each project to `qwen serve` as a `--workspace`:

```bash
mkdir -p ~/.config/qwen-code && openssl rand -hex 32 > ~/.config/qwen-code/server-token && chmod 600 ~/.config/qwen-code/server-token
```

```bash
systemctl --user enable --now qwen4-code
```

Point Qwen Code's own settings at the model API, as on macOS. On Linux the web UI:

- restarts the daemon with `systemctl --user restart qwen4-code` after you add or change a project
  (`"code_service"` in `webui.json` names another unit; `null` turns restarts off);
- clones GitHub repos into `~/.cache/qwen-code/containers` (`"code_containers"` overrides it).

## 8. Checklist

- [ ] `llama-server` answers `curl -H "Authorization: Bearer $(cat ~/.config/qwen4/api-key)" 127.0.0.1:8080/v1/models`
- [ ] Chat replies and web search work at `127.0.0.1:8090`
- [ ] VRAM has room for the image model with the LLM loaded (`amd-smi`)
- [ ] An SDXL render finishes in Image mode
- [ ] Services come back after a reboot (`systemctl --user status`)
- [ ] With Cloudflare Access on, `require_access` is `true` before the tunnel goes live
