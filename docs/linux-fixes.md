# Linux fixes

Issues from a Linux install/run review of this repo (2026-12-06). Each one has where it is, what goes wrong, the
fix, and how to check it. Work through them in order; the first sections matter most.

## Before you start

- Target: Ubuntu 24.04, x86-64, Python 3.12, systemd **user** units, AMD (ROCm/Vulkan) or NVIDIA GPU.
- All OS differences go through `hostos.py` (`IS_MAC`, `IS_LINUX`, `config_dir()`, `cache_dir()`,
  `tool_dirs()`, `tool_path()`, `restart_service()`). Put new OS branches there or use its flags; don't
  test `sys.platform` in other modules.
- The Linux guide is `docs/linux.md`; the units are in `deploy/systemd/`; Qwen Code's launcher is
  `deploy/shiel-code.sh`.
- The working tree may hold uncommitted edits that change "Mac" wording to "host". Keep them.
- Don't break macOS: every change must leave the Mac path working (launchd, Seatbelt, Draw Things, MLX).
- Run the tests after each section: `venv/bin/python -m unittest discover tests`. Add tests where a fix
  changes code (not docs).

### Already verified, don't chase

- **bwrap `--die-with-parent` does NOT kill agents when the request thread exits.** It was reported, then
  tested on Linux with the exact flags in `code_sandbox.bwrap_args` (including `--unshare-pid`); the
  sandboxed process survives. Leave it as is.
- Case-sensitive filenames: all static and import references match the files on disk.
- Python 3.12: everything compiles; no removed APIs are used.
- `deploy/shiel-code.sh` is executable and has no BSD-only flags.
- Secrets are written 0600; the `${VAR}` names in `shiel-server.service` match `llama-server.env.example`.

### What was tested on Linux

In an Ubuntu 24.04 container: 575 unit tests, 1 failure (`test_sysstats.test_disks_mark_what_they_hold`,
see L4). `server.py` starts and serves `/`, `/app.js`, `/api/config`, `/api/image/models`, `/api/code/status`
once `~/.config/shiel/api-key` exists. Never tested: FLUX.2 / Krea 2 renders on ComfyUI, bwrap under
Ubuntu's AppArmor profile, the units on a real systemd host.

---

## A. Install blockers and likely failures (docs and units)

### A1. llama.cpp build has no clone step and no build packages
- **Where:** `docs/linux.md` §2 (around lines 30–48).
- **Problem:** No `git clone` of llama.cpp, yet the start command and `deploy/systemd/llama-server.env.example`
  assume `~/llama.cpp/build-vulkan`. A fresh Ubuntu lacks `cmake` and `build-essential`; the Vulkan build
  also needs `libvulkan-dev` and `glslc` (`find_package(Vulkan COMPONENTS glslc)`).
- **Fix:** Before the cmake commands add:
  ```bash
  sudo apt install build-essential cmake git libvulkan-dev glslc libcurl4-openssl-dev
  ```
  ```bash
  git clone https://github.com/ggml-org/llama.cpp ~/llama.cpp && cd ~/llama.cpp
  ```
  Note that the CUDA build needs the CUDA toolkit (`nvcc`) and the HIP build needs ROCm installed first.
- **Check:** Following §2 from a clean 24.04 produces `~/llama.cpp/build-vulkan/bin/llama-server`.

### A2. Units the docs depend on are never enabled
- **Where:** `docs/linux.md` §4 (the `enable --now shiel-server shiel-app` line), §6, §7.
- **Problem:**
  - §7's Qwen Code settings use `http://127.0.0.1:8081/v1`, and `qwen-acp` uses `shiel-apiproxy.service`
    (`shiel/code/codemode.py` defaults to 8081), but nothing enables `shiel-apiproxy`, so Code mode gets "connection refused".
  - §6 never enables `comfyui.service`, so Image mode shows "engine unavailable".
- **Fix:** In §7 add `systemctl --user enable --now shiel-apiproxy` (or switch the example to `:8080`). In §6
  add `systemctl --user enable --now comfyui`. In the §4 table, mark `api-proxy.json` as optional: `api_proxy.py`
  has defaults.
- **Check:** Following the doc start to finish leaves 8080, 8081 (if Code mode), 8090, 8188 (if images) listening.

### A3. ComfyUI and Shiel look at different model folders
- **Where:** `deploy/systemd/comfyui.service`, `docs/linux.md` §6, `shiel/image/imagegen.py` (`SHARED`, `COMFY_TEMP` ~line
  217, the model checks ~lines 529–532 and 583–590).
- **Problem:** Shiel decides a model is installed by looking in `~/ComfyUI-Shared/models/{checkpoints,
  diffusion_models,text_encoders,vae}` and writes LoRAs to `~/ComfyUI-Shared/models/loras`. On the Mac,
  ComfyUI runs with `--base-directory ~/ComfyUI-Shared`; the Linux unit doesn't, and the docs only say to
  "point extra_model_paths.yaml at" the folder without giving it. If the YAML misses a folder type,
  FLUX.2/Krea 2/LoRAs show up in Shiel but every render fails with "Value not in list". `COMFY_TEMP` also
  never matches ComfyUI's real temp dir, so temp PNGs pile up and every image goes through the `/view` fallback.
- **Fix:** Add `--base-directory %h/ComfyUI-Shared` to `ExecStart` in `comfyui.service` (same as the Mac).
  Update the unit's comment and §6 to match. Optionally also document the `extra_model_paths.yaml` alternative
  with every key listed: `checkpoints`, `vae`, `loras`, `diffusion_models`, `text_encoders`, `vae_approx`.
- **Check:** With the unit, a model file placed in `~/ComfyUI-Shared/models/diffusion_models` appears in
  ComfyUI's `/object_info` lists, and the image in `~/ComfyUI-Shared/temp` is deleted after a render.

### A4. No live previews while rendering
- **Where:** `deploy/systemd/comfyui.service`; the `/prompt` request in `shiel/image/imagegen.py` (~line 1380).
- **Problem:** The Mac launcher passes `--preview-method taesd --preview-size 512`; the unit doesn't, and
  ComfyUI defaults to no previews. The UI says "Live previews appear here as it renders".
- **Fix:** Add `--preview-method taesd --preview-size 512` to the unit. Better: also send
  `"extra_data": {"preview_method": "taesd"}` in the `/prompt` body so it works whatever ComfyUI was started
  with. In §6, tell users to put `taesdxl_decoder.pth` and `taef2_decoder.pth` in `models/vae_approx`.
- **Check:** Preview frames arrive over the websocket during an SDXL render.

### A5. Node is only found through nvm (qwen-acp and stdio MCP servers)
- **Where:** `code_agents.json` (`qwen-acp` `"path": ["~/.nvm/versions/node/*/bin"]`), `shiel/code/code_acp.py`
  (~lines 129–136, `_path_for`), `shiel/mcp/mcp_client.py` (~lines 346–350, child env), `deploy/systemd/shiel-app.service`
  (no PATH), `docs/linux.md` §7 (~line 212 claims fnm/volta/mise/asdf work).
- **Problem:** Under systemd the PATH is roughly `/usr/local/bin:/usr/bin:/bin`. Only `shiel-code.sh` searches
  fnm/volta/mise/asdf. An fnm user enabling `qwen-acp` gets `/usr/bin/env: 'node': No such file`; any
  `npx`/`uvx` MCP server fails with "Couldn't start npx". With apt's `nodejs`, they get Node 18, which is too old.
- **Fix:** Add a single helper in `hostos.py`, e.g. `node_dirs()`, returning existing bin dirs for nvm
  (prefer `~/.nvm/alias/default` when it resolves, else the newest), fnm, volta (`~/.volta/bin`), mise shims,
  asdf shims, and `~/.local/bin` for `uvx`. Use it in `code_acp._path_for` and in the MCP child's PATH
  (`hostos.tool_path()` + `node_dirs()`), and have `shiel-code.sh` use the same order. Fix the doc claim.
- **Check:** Unit test: with a fake `~/.local/share/fnm/.../bin/node` in a temp HOME, the PATH built for an
  ACP agent and for an MCP child includes it.

### A6. AMD GPU unreachable after a headless reboot
- **Where:** `docs/linux.md` §1 (~lines 21–26) and the `enable-linger` step (~line 131).
- **Problem:** The `render`/`video` group step is only in the ROCm bullet. With linger, `shiel-server` starts
  at boot before anyone logs in; `/dev/dri/renderD*` is `root:render 0660` and the logged-in-user ACL isn't
  there, so llama-server finds no Vulkan device.
- **Fix:** Move `sudo usermod -aG render,video $USER` (then log out and back in) into the general GPU step for
  all AMD users, Vulkan included.

### A7. Image input lost when moving llama-server to the unit
- **Where:** `deploy/systemd/llama-server.env.example` (`EXTRA_ARGS=` empty), `docs/linux.md` §2/§4.
- **Problem:** The §2 manual command has `--mmproj`; the env file doesn't, so image input silently stops after
  switching to `shiel-server.service`.
- **Fix:** Add an `MMPROJ` line (or a commented `EXTRA_ARGS="--mmproj ..."` example) to the env file and say
  so in §4. Also say to stop the manual llama-server and `server.py` from §2–§3 before enabling the units,
  or they crash-loop on "address in use".

### A8. Server crashes with a traceback when the key file is missing
- **Where:** `server.py:133` (`with open(KEY_PATH)` at import time).
- **Problem:** Running `server.py` before creating `~/.config/shiel/api-key` gives a raw `FileNotFoundError`.
- **Fix:** Catch it and exit with one clear line: where the key is expected and the `openssl rand` command
  from the docs. Same check in `api_proxy.py` if it reads the key at startup.

---

## B. Security issues in Code mode and network access

### B1. Sandbox makes all of `~/.local` readable
- **Where:** `hostos.py` `tool_dirs()` (~line 111 adds `~/.local/bin`), `shiel/code/code_acp.py` (~line 136 passes it on),
  `shiel/code/code_sandbox.py` `plan()` (~lines 237–240: any PATH dir named `bin` under home becomes its parent).
- **Problem:** `~/.local/bin` turns into `~/.local`, so agents can read shell histories
  (`~/.local/share/fish`), `~/.local/state`, Trash, other apps' data and Shiel's own checkout. Only
  `SENSITIVE` and `data/` are hidden. macOS doesn't hit this because `~/.local/bin` isn't on its agent PATH.
- **Fix:** In `plan()`, only widen `bin` → parent when the parent is not the home folder itself and not
  `~/.local` (in those cases add just the `bin` folder). Toolchains that really need the parent (nvm, volta)
  already come in through `TOOLCHAINS` or the `exe` rule.
- **Check:** Unit test in `tests/test_code_sandbox.py`: `plan(..., path_dirs=[home + "/.local/bin"])` reads
  include `~/.local/bin` and not `~/.local`; `~/.nvm/versions/node/v22/bin` still widens to its parent.

### B2. Auto mode's risky-command list only knows macOS tools
- **Where:** `shiel/code/code_policy.py` `_RISKY_CMDS` (~line 294).
- **Problem:** `launchctl`, `open`, `osascript` etc. are listed, but `systemctl`, `systemd-run`, `loginctl`,
  `xdg-open`, `gio`, `gsettings`, `dconf`, `setsid`, `pkexec`, `nmcli`, `at`, `busctl` aren't. In auto mode,
  `systemctl --user stop shiel-app` runs without asking. This matters most for the shared `qwen` daemon,
  which isn't sandboxed on Linux.
- **Fix:** Add them to the set (they're harmless on macOS).
- **Check:** Tests: each is classified as needing approval in auto mode.

### B3. Listening on the network without Access makes everyone an admin
- **Where:** `server.py` (`load_config`, default `listen` 127.0.0.1 ~line 122; the Access check
  ~lines 313–317), `shiel/ops/telemetry.py` (~lines 375–377, `is_admin(None)` is True unless `require_access`).
- **Problem:** On a headless box people will set `"listen": "0.0.0.0"` to reach it. Without Cloudflare
  Access every LAN visitor is an admin, and admins can add stdio MCP servers (they run any command) and import
  from any server path.
- **Fix:** At startup, if `listen` is not a loopback address and there's no Access verifier, refuse to start
  unless the config sets an explicit opt-in (e.g. `"allow_open_admin": true`), and print why. In
  `docs/linux.md` §3, recommend an SSH tunnel (`ssh -L 8090:127.0.0.1:8090 host`), Tailscale, or Cloudflare.
- **Check:** Test: `listen: 0.0.0.0` with no Access config exits non-zero with the message; with the opt-in, it starts.

### B4. Sandbox check is cached until Shiel restarts
- **Where:** `shiel/code/code_sandbox.py` `backend()` (`lru_cache`, ~line 108), `docs/linux.md` §7 AppArmor steps
  (~lines 262–281).
- **Problem:** If the AppArmor profile is installed while Shiel runs, Shiel keeps "no sandbox" while
  `shiel/code/code_sandbox.py status` (a fresh process) says `bwrap`.
- **Fix:** Add `systemctl --user restart shiel-app` after the profile step. Optionally re-probe once when the
  cached result is "none" and an agent is about to start.

---

## C. Minor

### C1. User units: `After=network-online.target` and `Wants=`
- **Where:** all of `deploy/systemd/*.service`.
- **Problem:** A user manager can't see `network-online.target`, so the line does nothing. `Wants=shiel-server`
  in `shiel-app`/`shiel-apiproxy` pulls in a crash-looping llama-server when it's run elsewhere or its env
  file isn't filled in.
- **Fix:** Drop `After=network-online.target`. Change `Wants=shiel-server.service` to only
  `After=shiel-server.service`, or document it. Note in the units that they assume `~/.config/shiel`
  (`SHIEL_CONFIG_DIR`/`XDG_CONFIG_HOME` would split the key file).
- **Also:** in `.github/workflows/tests.yml`, drop `|| true` from `systemd-analyze --user verify` (copy the
  units into a temp `$XDG_CONFIG_HOME/systemd/user` first if verify needs them installed).

### C2. Linux disk list (the failing test)
- **Where:** `shiel/ops/sysstats.py` `mounts()` / `disks()` (~lines 264–315); `tests/test_sysstats.py:83`.
- **Problem:** Empty when `/` is overlay (containers): the `/` fallback only runs on `OSError`. btrfs
  subvolumes and ZFS datasets each get their own entry; a separate `/boot` is listed; nfs/cifs can hang
  `statvfs`.
- **Fix:** If the list is empty, fall back to `/`. Dedupe by `statvfs().f_fsid`. Exclude `/boot`.
  Leave network filesystems out of `REAL_FS`. Make sure the "holds" role still lands on the volume that
  contains the data path (if the data path's `st_dev` matches no listed mount, mark the closest parent mount).
- **Check:** `test_disks_mark_what_they_hold` passes in an Ubuntu container (`docker run ubuntu:24.04`).

### C3. Image mode warms a big model on open
- **Where:** `shiel/image/imagegen.py` `warm()` (~lines 1623–1653).
- **Problem:** On the Mac, Draw Things makes this a no-op. On Linux, opening Image mode queues a 1-step render
  that loads FLUX.2/Krea 2 (9–13 GB) into the GPU memory llama-server uses, and keeps it for
  `idle_free_minutes`.
- **Fix:** Add an `imagegen.json` `"warm"` switch, defaulting to off when Draw Things isn't present (or only
  warm SDXL-size models).

### C4. Small Linux-only issues
- `shiel/code/code_policy.py:255` refuses a project folder named `library`/`Library` on Linux; only do that when `hostos.IS_MAC`.
- `shiel/code/code_sandbox.py` `classify` (~line 568): bwrap-hidden reads fail with ENOENT/EACCES, not EPERM, so no
  "Blocked: outside this project" hint. Also match those for paths outside the plan.
- `shiel/ops/sysstats.py:180`: AMD GPUs are named "GPU"; read `/sys/class/drm/cardN/device/product_name` or the PCI id.
- Snap tools (`/snap/bin` is in `tool_dirs()`) can't run inside bwrap (no_new_privs, `/run` tmpfs).
  Document "use nvm or NodeSource, not snap, for Node" in §7.
- `deploy/shiel-code.sh` (~line 40) takes the newest nvm Node; prefer `~/.nvm/alias/default`.
- `shiel/image/imagegen.py` ~lines 132–175: the time estimates were measured on an M1 Max. Optionally add CUDA/ROCm starting values.

### C5. Wording and docs
- `static/admin.html:199` says memory is counted "the way Activity Monitor does". Word it per host
  (Linux uses MemTotal − MemAvailable).
- `static/importer.js:21` Hermes placeholder is `/Users/name/.hermes`; `:35` Open WebUI placeholder is the
  in-container path. Use host-appropriate examples. In `shiel/importers/importer.py` (~lines 345, 361), report
  `PermissionError` instead of "Nothing was found at that path", and pass `onerror` to `os.walk`.
- `README.md` ~lines 167 and 494 clone `TigerFeng37/chat.feng.works.git`. The correct repo is
  `https://github.com/TigerFeng37/frith-app.git` (as `docs/linux.md` already uses): replace every
  `chat.feng.works.git` clone URL with it. Grep the whole repo for `chat.feng.works` and fix any other
  references to the repo URL (leave the site's domain alone where it means the website, not the repo).
- `README.md` ~lines 337–338 only describe `launchctl kickstart`; add the `systemctl --user restart shiel-code`
  case. Add "On Linux, follow docs/linux.md" at the top of Quick start.
- `static/settings.js:890`, `shiel/code/codemode.py:21`, `shiel/code/code_sandbox.py:33` point to `MAINTENANCE.md`, which is
  git-ignored. Point them at `docs/linux.md` §7 or the `shiel/code/code_sandbox.py` docstring.
- `static/setup.js` (a prototype with mock data): Linux mocks name `shiel.service` and `~/.local/share/shiel`
  (real: `shiel-app.service`, `<repo>/data`), and Krea 2 is labelled "Apple Silicon only". Fix the names, or
  keep it off the served path.
- `docs/linux.md` §6: give download sources for the FLUX.2 klein files (the 9B repo is gated on Hugging Face,
  so say a token is needed) and the Krea 2 files.

### C6. CI
- `.github/workflows/tests.yml` turns off `kernel.apparmor_restrict_unprivileged_userns` instead of testing the
  documented AppArmor profile. Prefer installing the profile from the docs and running the sandbox tests
  under it.
- Add a smoke step: create a key in a temp `SHIEL_CONFIG_DIR`, start `server.py`, `curl` `/`, `/app.js`
  and `/api/config`, expect 200.

---

## Done when

- All unit tests pass on macOS and in an Ubuntu 24.04 container.
- New tests exist for B1, B2, B3, A5, C2.
- `docs/linux.md` can be followed top to bottom on a clean Ubuntu 24.04 with no missing step.
- Still needs real hardware afterwards: one SDXL, one FLUX.2 and one Krea 2 render (one with a LoRA) on
  ComfyUI, and a `qwen-acp` session under the AppArmor profile.
