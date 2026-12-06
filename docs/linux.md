# Running on Linux

The web UI was built on macOS. Linux x86-64 is the first other platform it targets: the unit tests run on
Ubuntu in CI, but the full setup below hasn't been run on real hardware yet. The code picks the right
paths and service manager by itself (`hostos.py`), so no Python edits are needed. What differs:

| Part | On macOS | On Linux |
|---|---|---|
| Services | launchd agents | systemd user units from `deploy/systemd/` ([below](#4-services-systemd)) |
| Image models | Draw Things (default), ComfyUI / `mlx_engine.py` | ComfyUI for SDXL / SD 1.5, FLUX.2 klein, and Krea 2 Turbo ([below](#6-image-generation)) |
| Code mode | restarts `local.frith.code` with `launchctl`; Seatbelt sandbox | restarts `frith-code` with `systemctl --user`; `bubblewrap` sandbox ([below](#7-code-mode)) |
| Config dir | `~/.config/frith` | `$XDG_CONFIG_HOME/frith` (normally the same `~/.config/frith`) |

The example machine throughout is an Ubuntu 24.04 desktop with an i7-12700K, 32 GB RAM and a
Radeon AI PRO R9700 (RDNA4, gfx1201, 32 GB VRAM); NVIDIA/CUDA notes are included where they differ.

## 1. GPU drivers

- **NVIDIA (CUDA):** install the proprietary NVIDIA driver and the CUDA toolkit (`nvidia-smi` should show your
  GPU). PyTorch and ComfyUI use standard CUDA wheels.
- **AMD — Vulkan** needs only Mesa's RADV driver, which Ubuntu ships. Check with `vulkaninfo --summary` from the
  `vulkan-tools` package.
- **AMD — ROCm** is AMD's compute stack. It's also what PyTorch and ComfyUI need on AMD GPUs. Install it from AMD's docs
  ([Radeon on ROCm](https://rocm.docs.amd.com/projects/radeon-ryzen/en/latest/)), checking the
  compatibility matrix for your Ubuntu release. Then add your user to the `render` and `video` groups and
  log in again.

On AMD, you'll need ROCm anyway if you want image generation.

## 2. llama-server

Build llama.cpp for your GPU (CUDA, Vulkan, or ROCm/HIP; on AMD, compare Vulkan and ROCm with `llama-bench`
on your model):

```bash
# NVIDIA (CUDA)
cmake -B build-cuda -DGGML_CUDA=ON && cmake --build build-cuda -j --config Release
```

```bash
# AMD / generic (Vulkan)
cmake -B build-vulkan -DGGML_VULKAN=ON && cmake --build build-vulkan -j --config Release
```

```bash
# AMD (ROCm/HIP — adjust AMDGPU_TARGETS for your card, e.g. gfx1201 for RDNA4, gfx1100 for RX 7900)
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
mkdir -p ~/.config/frith && openssl rand -hex 32 > ~/.config/frith/api-key && chmod 600 ~/.config/frith/api-key
```

```bash
~/llama.cpp/build-vulkan/bin/llama-server -m ~/models/model.gguf --mmproj ~/models/mmproj.gguf --alias qwen4-35b-a3b --jinja -fa on -ngl 999 -c 65536 -np 2 --host 127.0.0.1 --port 8080 --api-key-file ~/.config/frith/api-key
```

`--alias` is the name the web UI sends. To use another name, set it in `~/.config/frith/webui.json`, along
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
git clone https://github.com/TigerFeng37/chat.feng.works.git ~/.local/share/frith-app && cd ~/.local/share/frith-app && python3 -m venv venv && venv/bin/pip install -r requirements.txt
```

Ubuntu 24.04's Python is 3.12, which works. Run `venv/bin/python server.py` and open
<http://127.0.0.1:8090>.

## 4. Services (systemd)

User units replace the launchd agents. `deploy/systemd/` has one per service, written for the repo at
`~/.local/share/frith-app`:

| Unit | Runs | Needs |
|---|---|---|
| `frith-server.service` | llama-server on :8080 | `~/.config/frith/llama-server.env` (copy `llama-server.env.example`) |
| `frith-app.service` | `server.py` on :8090 | the venv from step 3 |
| `frith-apiproxy.service` | `api_proxy.py` on :8081 (optional) | `~/.config/frith/api-proxy.json` |
| `frith-code.service` | `qwen serve` on :4170 (optional) | Qwen Code ([section 7](#7-code-mode)) |
| `comfyui.service` | ComfyUI on :8188 (optional) | ComfyUI in `~/ComfyUI` with its own venv ([section 6](#6-image-generation)) |

Copy the units and the llama-server settings, then fill in the paths in `llama-server.env`:

```bash
mkdir -p ~/.config/systemd/user && cp ~/.local/share/frith-app/deploy/systemd/*.service ~/.config/systemd/user/
```

```bash
cp ~/.local/share/frith-app/deploy/systemd/llama-server.env.example ~/.config/frith/llama-server.env
```

Then enable the ones you use, and let them run without anyone logged in:

```bash
systemctl --user daemon-reload && systemctl --user enable --now frith-server frith-app
```

```bash
sudo loginctl enable-linger $USER
```

Logs go to the journal, so there's no `~/Library/Logs`:

```bash
journalctl --user -u frith-app -f
```

Restarting a service: `systemctl --user restart frith-app`.

## 5. Web search, API proxy, Cloudflare

These work the same as on macOS.

- **SearXNG** runs well in Docker on port 8888, with `formats: [html, json]` in its settings.
- **The API proxy** needs `~/.config/frith/api-proxy.json` (the example is at the top of `api_proxy.py`).
- **Cloudflare:** install `cloudflared` from Cloudflare's apt repository. `cloudflared service install`
  sets it up as a system service.

## 6. Image generation

There's one GPU, so the LLM and the image model share 32 GB of VRAM. llama-server keeps its memory the
whole time. The web UI unloads image models after `idle_free_minutes`, but only that frees VRAM. Plan for
the LLM plus one image model fitting together.

**ComfyUI.** Clone ComfyUI into `~/ComfyUI`, create a venv at `~/ComfyUI/venv`, install PyTorch for your GPU
(CUDA on NVIDIA, or follow AMD's guide for ROCm: [ComfyUI on Radeon RX 9000](https://rocm.blogs.amd.com/artificial-intelligence/comfyui-radeon-9000/README.html)
or the [ROCm ComfyUI docs](https://rocm.docs.amd.com/projects/comfyui/en/latest/)), then install ComfyUI's
`requirements.txt`. Run it on `127.0.0.1:8188`, and point its `extra_model_paths.yaml` at the shared models
folder (`~/ComfyUI-Shared/models`, see the README).

**SDXL / SD 1.5** use the ComfyUI path that macOS uses too, so they need no changes. Drop any `.safetensors`
checkpoint into `~/ComfyUI-Shared/models/checkpoints/` and it will appear automatically using its baked-in VAE
(putting `sdxl-vae-fp16-fix.safetensors` in `~/ComfyUI-Shared/models/vae/` is optional, and recommended if a
checkpoint produces NaN/black images in fp16). An SDXL checkpoint needs about 7–9 GB of VRAM while it renders.

**FLUX.2 klein 9B.** Drop the ComfyUI `.safetensors` files into `~/ComfyUI-Shared/models/`:

- `diffusion_models/flux-2-klein-9b-fp8.safetensors`
- `text_encoders/qwen_3_8b_fp8mixed.safetensors`
- `vae/flux2-vae.safetensors`

Frith detects them and runs FLUX.2 klein through ComfyUI automatically (no `imagegen.json` needed). To use
different filenames or quants (for example bf16), override `"files"` in `~/.config/frith/imagegen.json`:

```json
{
  "models": {
    "flux2-klein-9b": {
      "files": {
        "unet": "<klein 9B diffusion model>.safetensors",
        "clip": "<Qwen3-8B text encoder>.safetensors",
        "vae": "flux2-vae.safetensors"
      }
    }
  }
}
```

Use an fp8 transformer if VRAM is tight; ComfyUI offloads the text encoder to system RAM between prompts. The
full bf16 model needs ~26 GB, so it only fits next to a small LLM. FLUX.2 [klein] 9B is under a non-commercial
license.

**Krea 2 Turbo.** Drop the Comfy-Org Krea 2 `.safetensors` files
([Comfy-Org/Krea-2](https://huggingface.co/Comfy-Org/Krea-2)) into `~/ComfyUI-Shared/models/`:

- `diffusion_models/krea2_turbo_fp8_scaled.safetensors`
- `text_encoders/qwen3vl_4b_fp8_scaled.safetensors`
- `vae/qwen_image_vae.safetensors`

Frith detects them and runs Krea 2 Turbo (and Krea 2 LoRAs) natively on ComfyUI using ComfyUI's `krea2` CLIP
loader (make sure your ComfyUI checkout is up to date). To use another quant such as `krea2_turbo_bf16.safetensors`
or `qwen3vl_4b_bf16.safetensors`, override `"files"` under `"krea2-turbo"` in `~/.config/frith/imagegen.json`.
Krea 2 Turbo is under the Krea 2 Community License.

`mlx_engine.py` and its `MLX_ENGINE_*` settings are Apple Silicon only; leave the MLX engine out on Linux.

## 7. Code mode

Qwen Code runs on Linux. Install Node.js 20+ (Ubuntu 24.04's apt `nodejs` is 18, which is too old; install via
`nvm`, NodeSource, or similar — `deploy/frith-code.sh` automatically picks up `nvm`, `fnm`, `volta`, `mise`,
and `asdf` on `PATH`), then install Qwen Code into its own folder:

```bash
npm install --prefix ~/.local/share/qwen-code @qwen-code/qwen-code
```

Create the daemon's bearer token and point Qwen Code's `~/.config/qwen-code/settings.json` at Frith's model
API (`127.0.0.1:8081/v1` if running `frith-apiproxy`, or `127.0.0.1:8080/v1` for `llama-server` directly;
`deploy/frith-code.sh` exports `FRITH_MODEL_KEY` from `~/.config/frith/api-key`):

```bash
mkdir -p ~/.config/qwen-code && openssl rand -hex 32 > ~/.config/qwen-code/server-token && chmod 600 ~/.config/qwen-code/server-token
```

```json
{
  "security": {"auth": {"selectedType": "openai"}},
  "modelProviders": {
    "openai": [
      {"id": "qwen4-35b-a3b", "name": "Frith", "baseUrl": "http://127.0.0.1:8081/v1", "envKey": "FRITH_MODEL_KEY"}
    ]
  },
  "model": {"name": "qwen4-35b-a3b"}
}
```

Then start the unit. `deploy/frith-code.sh` (what `frith-code.service` runs) reads
`~/.config/qwen-code/projects.json` and passes each project to `qwen serve` as a `--workspace`:

```bash
systemctl --user enable --now frith-code
```

On Linux the web UI:

- restarts the daemon with `systemctl --user restart frith-code` after you add or change a project
  (`"code_service"` in `webui.json` names another unit; `null` turns restarts off);
- clones GitHub repos into `~/.cache/qwen-code/containers` (`"code_containers"` overrides it).

**Per-session sandboxed agents (`qwen-acp`).** If you enable ACP agents in `webui.json`
(`"code_agents": {"enabled": ["qwen", "qwen-acp"]}`, which also uses `frith-apiproxy.service`), Frith
sandboxes each agent process with `bubblewrap` (`bwrap`). Install it:

```bash
sudo apt install bubblewrap
```

Ubuntu 24.04 restricts unprivileged user namespaces with AppArmor by default, which causes `bwrap` to fail
with `setting up uid map: Permission denied` (leaving agents unprotected, or refusing to start under
`code_sandbox.mode: "required"`). Grant `bwrap` an AppArmor profile:

```bash
sudo tee /etc/apparmor.d/bwrap >/dev/null <<'EOF'
abi <abi/4.0>,
include <tunables/global>

profile bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,
  include if exists <local/bwrap>
}
EOF
sudo systemctl reload apparmor
```

Check that Frith sees the sandbox:

```bash
~/.local/share/frith-app/venv/bin/python ~/.local/share/frith-app/code_sandbox.py status
```

It should print `bwrap`. (The shared `qwen serve` daemon's `code_sandbox.daemon` option is macOS Seatbelt
only; on Linux, use `qwen-acp` for sandboxed sessions.)

## 8. Checklist

- [ ] `llama-server` answers `curl -H "Authorization: Bearer $(cat ~/.config/frith/api-key)" 127.0.0.1:8080/v1/models`
- [ ] Chat replies and web search work at `127.0.0.1:8090`
- [ ] VRAM has room for the image model with the LLM loaded (`nvidia-smi` or `amd-smi`)
- [ ] An SDXL render finishes in Image mode
- [ ] Services come back after a reboot (`systemctl --user status`)
- [ ] If using ACP Code agents, `code_sandbox.py status` prints `bwrap`
- [ ] With Cloudflare Access on, `require_access` is `true` before the tunnel goes live
