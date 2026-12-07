# Running on Linux

The web UI was built on macOS. Linux x86-64 is the first other platform it targets: the unit tests run on
Ubuntu in CI, but the full setup below hasn't been run on real hardware yet. The code picks the right
paths and service manager by itself (`hostos.py`), so no Python edits are needed. What differs:

| Part | On macOS | On Linux |
|---|---|---|
| Services | launchd agents | systemd user units from `deploy/systemd/` ([below](#4-services-systemd)) |
| Image models | Draw Things (default), ComfyUI / `mlx_engine.py` | ComfyUI for SDXL / SD 1.5, FLUX.2 klein, and Krea 2 Turbo ([below](#6-image-generation)) |
| Code mode | restarts `local.shiel.code` with `launchctl`; Seatbelt sandbox | restarts `shiel-code` with `systemctl --user`; `bubblewrap` sandbox ([below](#7-code-mode)) |
| Config dir | `~/.config/shiel` | `$XDG_CONFIG_HOME/shiel` (normally the same `~/.config/shiel`) |

The example machine throughout is an Ubuntu 24.04 desktop with an i7-12700K, 32 GB RAM and a
Radeon AI PRO R9700 (RDNA4, gfx1201, 32 GB VRAM); NVIDIA/CUDA notes are included where they differ.

## One-click install (bundled runtimes & auto-benchmarking)

```bash
curl -fsSL https://raw.githubusercontent.com/shiel-app/shiel-app/main/install.sh | bash
```

Like ComfyUI's Linux packaging (`uv` + pip GPU wheels + bundled runtimes), Shiel's Linux one-click
installer bundles its user-space dependencies into `~/.local/share/shiel-app` with **no `sudo`**:

- **Python 3.12 (`uv`):** isolated venv in `~/.local/share/shiel-app/venv`.
- **Node.js 22 LTS:** standalone official tarball verified against `SHASUMS256.txt` in `~/.local/share/shiel-app/node` (avoids Ubuntu 24.04's older apt Node 18 and Snap's `bwrap` sandbox restrictions; picked up automatically by `shiel-code.sh`, `qwen-acp`, and MCP `npx` servers).
- **CUDA runtime (`cudart`):** bundled automatically alongside `llama.cpp` (CUDA 12.8 or CUDA 13.5 matching your NVIDIA driver) into `~/.local/share/shiel-app/runtimes/cuda/lib` — only the host NVIDIA display driver is needed, not `nvidia-cuda-toolkit`.
- **ROCm user-space libraries:** on AMD GPUs without `/opt/rocm`, Shiel bundles `rocm[libraries]` via `uv` from AMD's wheel index (`https://repo.amd.com/rocm/whl-multi-arch/`) for both ROCm LLM inference and ComfyUI. Only the Linux kernel `amdgpu` driver and `render`/`video` group membership are needed on the host.
- **Multi-engine bundling & auto-benchmarking:** during setup, Shiel bundles the eligible inference engines for your GPU, benchmarks them sequentially on your chosen model and use-case profile (`balanced`, `chat`, or `code`), keeps the fastest engine, and deletes the rest:
  - **NVIDIA Linux:** `llama.cpp` (CUDA 12/13), **Strata** (`Niko1221/Strata`, bundles its own CUDA runtime), and **Basalt** (`jesdga95/basalt`, on Blackwell `sm_120`/`sm_121` cards with driver 580+ and glibc 2.38+).
  - **AMD Linux:** benchmarks **ROCm vs Vulkan** head-to-head across `llama.cpp` (Vulkan via Mesa RADV), `llama.cpp` (ROCm/HIP), and **Radiance** (`StillDeadcode/radiance`, via `stilldeadcode/radiance` Docker image or local `radiance` binary; plus Radiance's Vulkan backend when exposed by the build).
  - You can re-run benchmarking anytime with `shiel bench --profile code` (or `--profile chat` / `--profile balanced`, and `--radiance-vulkan` on AMD).

The manual sections below are still available if you prefer to build or manage components yourself.

## 1. GPU drivers

- **NVIDIA (CUDA):** install the proprietary NVIDIA driver and the CUDA toolkit (`nvidia-smi` should show your
  GPU). PyTorch and ComfyUI use standard CUDA wheels.
- **AMD (Vulkan and ROCm):** add your user to the `render` and `video` groups, then log out and back in:
  ```bash
  sudo usermod -aG render,video $USER
  ```
  (This is required for **both** Vulkan and ROCm: when systemd starts `shiel-server` at boot via
  `enable-linger` before anyone logs in, `/dev/dri/renderD*` is only accessible to the `render` group.)
  - **Vulkan** needs only Mesa's RADV driver, which Ubuntu ships. Check with `vulkaninfo --summary` from the
    `vulkan-tools` package.
  - **ROCm** is AMD's compute stack, and what PyTorch and ComfyUI need on AMD GPUs. Install it from AMD's docs
    ([Radeon on ROCm](https://rocm.docs.amd.com/projects/radeon-ryzen/en/latest/)), checking the
    compatibility matrix for your Ubuntu release.

On AMD, you'll need ROCm anyway if you want image generation.

## 2. llama-server

Install the build tools and clone llama.cpp (Vulkan builds need `libvulkan-dev` and `glslc`; CUDA builds need
the CUDA toolkit `nvcc`; ROCm/HIP builds need ROCm installed first):

```bash
sudo apt install build-essential cmake git libvulkan-dev glslc libcurl4-openssl-dev
```

```bash
git clone https://github.com/ggml-org/llama.cpp ~/llama.cpp && cd ~/llama.cpp
```

Build llama.cpp for your GPU (on AMD, compare Vulkan and ROCm with `llama-bench` on your model):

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
mkdir -p ~/.config/shiel && openssl rand -hex 32 > ~/.config/shiel/api-key && chmod 600 ~/.config/shiel/api-key
```

```bash
~/llama.cpp/build-vulkan/bin/llama-server -m ~/models/model.gguf --mmproj ~/models/mmproj.gguf --alias qwen4-35b-a3b --jinja -fa on -ngl 999 -c 65536 -np 2 --host 127.0.0.1 --port 8080 --api-key-file ~/.config/shiel/api-key
```

`--alias` is the name the web UI sends. To use another name, set it in `~/.config/shiel/webui.json`, along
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
git clone https://github.com/shiel-app/shiel-app.git ~/.local/share/shiel-app && cd ~/.local/share/shiel-app && python3 -m venv venv && venv/bin/pip install -r requirements.txt
```

Ubuntu 24.04's Python is 3.12, which works. Run `venv/bin/python server.py` and open
<http://127.0.0.1:8090>.

**Reaching a headless box.** Keep `"listen": "127.0.0.1"` in `webui.json` and connect over an SSH tunnel
(`ssh -L 8090:127.0.0.1:8090 your-host`), Tailscale, Cloudflare Access, or Shiel's built-in auth. Shiel
refuses to bind a non-loopback address without authentication (every visitor would be an admin with Code mode
and local stdio MCP access) unless you explicitly set `"allow_open_admin": true` in `webui.json`. For the
same reason, a server with no sign-in only answers requests addressed to `localhost`/`127.0.0.1` that carry no
proxy headers: an SSH tunnel works as is, while Tailscale Serve, a reverse proxy or a tunnel needs built-in
auth or Cloudflare Access (or extra names in `"allowed_hosts"`).

## 4. Services (systemd)

User units replace the launchd agents. `deploy/systemd/` has one per service, written for the repo at
`~/.local/share/shiel-app` and config in `~/.config/shiel`:

| Unit | Runs | Needs |
|---|---|---|
| `shiel-server.service` | llama-server on :8080 | `~/.config/shiel/llama-server.env` (copy `llama-server.env.example`) |
| `shiel-app.service` | `server.py` on :8090 | the venv from step 3 |
| `shiel-apiproxy.service` | `api_proxy.py` on :8081 (optional; needed for Code mode) | `~/.config/shiel/api-proxy.json` (optional; has defaults) |
| `shiel-code.service` | `qwen serve` on :4170 (optional) | Qwen Code ([section 7](#7-code-mode)) |
| `comfyui.service` | ComfyUI on :8188 (optional) | ComfyUI in `~/ComfyUI` with its own venv ([section 6](#6-image-generation)) |

Stop the manual `llama-server` and `server.py` from sections 2–3 before enabling the units (otherwise the
units will crash-loop with "address already in use"). Copy the units and the llama-server settings, then fill
in the paths in `llama-server.env` (add `--mmproj /path/to/mmproj.gguf` to `EXTRA_ARGS` if you want image
input):

```bash
mkdir -p ~/.config/systemd/user && cp ~/.local/share/shiel-app/deploy/systemd/*.service ~/.config/systemd/user/
```

```bash
cp ~/.local/share/shiel-app/deploy/systemd/llama-server.env.example ~/.config/shiel/llama-server.env
```

Then enable the ones you use, and let them run without anyone logged in:

```bash
systemctl --user daemon-reload && systemctl --user enable --now shiel-server shiel-app
```

```bash
sudo loginctl enable-linger $USER
```

Logs go to the journal, so there's no `~/Library/Logs`:

```bash
journalctl --user -u shiel-app -f
```

Restarting a service: `systemctl --user restart shiel-app`.

## 5. Web search, API proxy, Cloudflare

These work the same as on macOS.

- **SearXNG** runs well in Docker on port 8888, with `formats: [html, json]` in its settings.
- **The API proxy** needs `~/.config/shiel/api-proxy.json` (the example is at the top of `api_proxy.py`).
- **The API proxy** (`api_proxy.py`) also hosts Shiel's **Model Broker** (`shiel/runtime/broker.py`). With an optional `~/.config/shiel/models.json`, it dynamically loads, sleeps, and hot-swaps multiple local LLM models across `llama-server`, `Strata`, `Basalt`, and `Radiance` using turn-level leases so concurrent coding agents and chats never break mid-turn.
- **Linux swap & VRAM hot-swapping tips:**
  - Keep `load_mode: "mmap"` (the default; never `mlock` on switchable models) so evicted GGUF weights stay warm in Linux's file page cache (`~1–3 s` reload into VRAM over PCIe) with zero swap write amplification. Avoid `dio` (DirectIO) when you have plenty of host RAM.
  - **NVIDIA drivers R570+ (`cuda-checkpoint`):** When `cuda-checkpoint` is installed on `PATH`, sleeping workers (`llama`, `Strata`, `Basalt`) automatically evacuate VRAM to host RAM and restore without losing in-RAM KV / hybrid-SSM checkpoints.
  - **cgroup v2 + `zram`:** Configure `zram` (25–50% of RAM) alongside disk swap for anonymous state (KV caches, Python/ComfyUI heaps, checkpointed CUDA contexts). When host RAM is tight during a handoff, `shiel/runtime/memctl.py` proactively triggers cgroup v2 `memory.reclaim` (or anonymous-only `process_madvise(MADV_PAGEOUT)`, never touching `.gguf` mappings).
- **Cloudflare:** install `cloudflared` from Cloudflare's apt repository. `cloudflared service install`
  sets it up as a system service.

## 6. Image generation

There's one GPU, so the LLM and the image model share VRAM. When `api_proxy.py` is running, `shiel/image/imagegen.py` coordinates GPU leases with the Model Broker: if an image model fits alongside the LLM it runs co-resident; if VRAM is tight (`yield_policy: "auto"`), the Broker drains in-flight LLM turns, sleeps/unloads the LLM, renders the queued image batch in one lease, and immediately frees ComfyUI (`POST /free`) when an LLM request is waiting (or leaves ComfyUI warm with on-demand reclamation via `/api/internal/image/reclaim`). Without the Broker, ComfyUI still unloads image models after `idle_free_minutes`.

**ComfyUI.** Clone ComfyUI into `~/ComfyUI`, create a venv at `~/ComfyUI/venv`, install PyTorch for your GPU
(CUDA on NVIDIA, or follow AMD's guide for ROCm: [ComfyUI on Radeon RX 9000](https://rocm.blogs.amd.com/artificial-intelligence/comfyui-radeon-9000/README.html)
or the [ROCm ComfyUI docs](https://rocm.docs.amd.com/projects/comfyui/en/latest/)), then install ComfyUI's
`requirements.txt`. Enable and start the ComfyUI user unit:

```bash
systemctl --user enable --now comfyui
```

`comfyui.service` starts ComfyUI on `127.0.0.1:8188` with `--base-directory ~/ComfyUI-Shared --preview-method taesd --preview-size 512`,
so its models, temp, and output folders match Shiel automatically without `extra_model_paths.yaml`. (If you
run ComfyUI yourself without `--base-directory`, set every folder type in `extra_model_paths.yaml`:
`checkpoints`, `vae`, `loras`, `diffusion_models`, `text_encoders`, and `vae_approx`.)

For live step-by-step previews in Image mode, download the TAESD decoders (`taesdxl_decoder.pth` for SDXL,
`taef2_decoder.pth` for FLUX.2) into `~/ComfyUI-Shared/models/vae_approx/`.

**SDXL / SD 1.5** use the ComfyUI path that macOS uses too, so they need no changes. Drop any `.safetensors`
checkpoint into `~/ComfyUI-Shared/models/checkpoints/` and it will appear automatically using its baked-in VAE
(putting `sdxl-vae-fp16-fix.safetensors` in `~/ComfyUI-Shared/models/vae/` is optional, and recommended if a
checkpoint produces NaN/black images in fp16). An SDXL checkpoint needs about 7–9 GB of VRAM while it renders.

**FLUX.2 klein 9B.** Download the `.safetensors` files into `~/ComfyUI-Shared/models/`:

- `diffusion_models/flux-2-klein-9b-fp8.safetensors` from [black-forest-labs/FLUX.2-klein-9b-fp8](https://huggingface.co/black-forest-labs/FLUX.2-klein-9b-fp8) *(gated on Hugging Face — accept the license and sign in with a Hugging Face token)*
- `text_encoders/qwen_3_8b_fp8mixed.safetensors` and `vae/flux2-vae.safetensors` from [Comfy-Org/Flux-2-Klein-9B](https://huggingface.co/Comfy-Org/Flux-2-Klein-9B)

Shiel detects them and runs FLUX.2 klein through ComfyUI automatically (no `imagegen.json` needed). To use
different filenames or quants (for example bf16), override `"files"` in `~/.config/shiel/imagegen.json`:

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

**Krea 2 Turbo.** Download the Comfy-Org Krea 2 `.safetensors` files from
[Comfy-Org/Krea-2](https://huggingface.co/Comfy-Org/Krea-2) into `~/ComfyUI-Shared/models/`:

- `diffusion_models/krea2_turbo_fp8_scaled.safetensors`
- `text_encoders/qwen3vl_4b_fp8_scaled.safetensors`
- `vae/qwen_image_vae.safetensors`

Shiel detects them and runs Krea 2 Turbo (and Krea 2 LoRAs) natively on ComfyUI using ComfyUI's `krea2` CLIP
loader (make sure your ComfyUI checkout is up to date). To use another quant such as `krea2_turbo_bf16.safetensors`
or `qwen3vl_4b_bf16.safetensors`, override `"files"` under `"krea2-turbo"` in `~/.config/shiel/imagegen.json`.
Krea 2 Turbo is under the Krea 2 Community License.

`mlx_engine.py` and its `MLX_ENGINE_*` settings are Apple Silicon only; leave the MLX engine out on Linux.

## 7. Code mode

Qwen Code runs on Linux. Install Node.js 20+ via `nvm` or NodeSource (Ubuntu 24.04's apt `nodejs` is 18, which
is too old, and **avoid the `snap` package** — snap binaries cannot run inside the `bubblewrap` sandbox).
`deploy/shiel-code.sh`, `qwen-acp`, and stdio MCP servers automatically pick up `nvm` (default alias or
newest), `fnm`, `volta`, `mise`, `asdf`, and `~/.local/bin` on `PATH`. Then install Qwen Code into its own
folder:

```bash
npm install --prefix ~/.local/share/qwen-code @qwen-code/qwen-code
```

Create the daemon's bearer token and point Qwen Code's `~/.config/qwen-code/settings.json` at Shiel's model
API (`127.0.0.1:8081/v1` via `shiel-apiproxy`, or `127.0.0.1:8080/v1` for `llama-server` directly;
`deploy/shiel-code.sh` exports `SHIEL_MODEL_KEY` from `~/.config/shiel/api-key`):

```bash
mkdir -p ~/.config/qwen-code && openssl rand -hex 32 > ~/.config/qwen-code/server-token && chmod 600 ~/.config/qwen-code/server-token
```

```json
{
  "security": {"auth": {"selectedType": "openai"}},
  "modelProviders": {
    "openai": [
      {"id": "qwen4-35b-a3b", "name": "Shiel", "baseUrl": "http://127.0.0.1:8081/v1", "envKey": "SHIEL_MODEL_KEY"}
    ]
  },
  "model": {"name": "qwen4-35b-a3b"}
}
```

Enable the API proxy (on `:8081`, used by both Qwen Code and `qwen-acp`) and the Qwen Code daemon.
`deploy/shiel-code.sh` (what `shiel-code.service` runs) reads `~/.config/qwen-code/projects.json` and passes
each project to `qwen serve` as a `--workspace`:

```bash
systemctl --user enable --now shiel-apiproxy shiel-code
```

On Linux the web UI:

- restarts the daemon with `systemctl --user restart shiel-code` after you add or change a project
  (`"code_service"` in `webui.json` names another unit; `null` turns restarts off);
- clones GitHub repos into `~/.cache/qwen-code/containers` (`"code_containers"` overrides it).

**Per-session sandboxed agents (`qwen-acp`).** If you enable ACP agents in `webui.json`
(`"code_agents": {"enabled": ["qwen", "qwen-acp"]}`, which also uses `shiel-apiproxy.service`), Shiel
sandboxes each agent process with `bubblewrap` (`bwrap`). Install it:

```bash
sudo apt install bubblewrap
```

Ubuntu 24.04 restricts unprivileged user namespaces with AppArmor by default, which causes `bwrap` to fail
with `setting up uid map: Permission denied` (leaving agents unprotected, or refusing to start under
`code_sandbox.mode: "required"`). Grant `bwrap` an AppArmor profile and restart Shiel:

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
systemctl --user restart shiel-app
```

Check that Shiel sees the sandbox:

```bash
~/.local/share/shiel-app/venv/bin/python ~/.local/share/shiel-app/code_sandbox.py status
```

It should print `bwrap`. (The shared `qwen serve` daemon's `code_sandbox.daemon` option is macOS Seatbelt
only; on Linux, use `qwen-acp` for sandboxed sessions.)

## 8. Checklist

- [ ] `llama-server` answers `curl -H "Authorization: Bearer $(cat ~/.config/shiel/api-key)" 127.0.0.1:8080/v1/models`
- [ ] Chat replies and web search work at `127.0.0.1:8090`
- [ ] VRAM has room for the image model with the LLM loaded (`nvidia-smi` or `amd-smi`)
- [ ] An SDXL render finishes in Image mode
- [ ] Services come back after a reboot (`systemctl --user status`)
- [ ] If using ACP Code agents, `shiel/code/code_sandbox.py status` prints `bwrap`
- [ ] With Cloudflare Access on, `require_access` is `true` before the tunnel goes live
