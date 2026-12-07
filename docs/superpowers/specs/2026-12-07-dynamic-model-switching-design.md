# Dynamic Model Switching, Multi-Agent Memory Management & Swap Hot-Swapping

Status: built 2026-12-07.

## Goal

Let a Shiel host serve multiple local LLM models (and coordinate LLMs alongside image generation) without breaking live conversations when multiple chat tabs, coding agents, or subagents run simultaneously, while using OS page cache, swap/zram, and GPU checkpointing safely across macOS, Linux, and Windows.

## Architecture

A central **Model Broker** (`shiel/runtime/broker.py`) hosted inside `api_proxy.py` (`:8081`) coordinates all LLM turn admissions and cross-workload GPU handoffs:

```
Web Chat (server.py :8090) ──┐
Qwen Code + Subagents ───────┼──► api_proxy.py :8081 (ModelBroker + RegistryStore)
ACP / Claude Code Pool ──────┤          │
External API Clients ────────┘          ├──► LlamaRouterWorker (--models-preset --no-models-autoload)
                                        ├──► StandaloneProcessWorker (llama / Strata / Basalt / Radiance)
Image Queue (imagegen.py) ──────────────┴──► ExternalEndpointWorker (existing :8080 / Ollama / LM Studio)
   (acquire_gpu / release_gpu / reclaim_now)
```

### Modules (`shiel/runtime/`)

| Module | Responsibility |
|---|---|
| `shiel/runtime/registry.py` | `ModelSpec`, mtime hot-reloading `RegistryStore` (`~/.config/shiel/models.json` with automatic fallback from `stack.json` + `webui.json` + `api-proxy.json`), task aliases (`shiel:default`, `shiel:fast`, `shiel:code`, `shiel:vision`), local GGUF/Ollama/mmproj discovery (`discover_local_models`), GGUF memory sizing, `mlock` sanitization, and `hybrid_ssm` detection. |
| `shiel/runtime/memctl.py` | Live `MemorySnapshot` + `can_fit()` admission control via `shiel/ops/sysstats.py`: macOS Metal wired budget (`iogpu.wired_limit_mb` / UBC page cache), Linux discrete VRAM + `zram` + cgroup v2 `memory.reclaim` + anonymous-only `process_madvise(MADV_PAGEOUT)` + NVIDIA R570+ `cuda-checkpoint`, and Windows dedicated-VRAM-only gating (excluding WDDM shared memory). |
| `shiel/runtime/engines.py` | Heterogeneous `EngineWorker` adapters: `LlamaRouterWorker` (`--models-preset`, `--no-models-autoload`, `--load-mode mmap`, slot save/restore), `StandaloneProcessWorker` (`llama`, `strata`, `basalt`, `radiance` on ephemeral loopback ports with `cuda-checkpoint` sleep/wake), and `ExternalEndpointWorker`. |
| `shiel/runtime/broker.py` | `ModelBroker` turn-level lease manager, anti-thrashing batched scheduler, co-residency packer, `SlotCacheManager` (LRU disk KV cache for full-attention models), idle reaper, and `acquire_gpu`/`release_gpu` coordinator. |

## Core Invariants & Decisions

1. **Turn-level leases (not session locks):** Conversations are stateless between HTTP turns; coding agents spend most wall-clock time running tools or awaiting approvals. The Broker never evicts or sleeps a model while `active_turns > 0`, and swaps cleanly between turns without breaking sessions.
2. **Anti-thrashing batched scheduling:** When Agent A and Agent B alternate requests for competing models that cannot co-fit, the Broker batches incoming turns for the currently loaded model up to `min_residency_s` (default `20s`) / `max_batch_window_s` (default `45s`) while bounding worst-case wait via `max_wait_s` (default `60s`).
3. **SSE keepalive during hot-swaps:** On streaming requests that queue behind a swap, `api_proxy.py` lazily sends `text/event-stream` headers and `: <status>\n\n` heartbeats every `keepalive_s` (default `5s`), preventing Cloudflare Tunnel's 100s idle timeout. `server.py` forwards these as `{"status": ...}` job events so the UI displays swap progress in `#chatTitleBusy`.
4. **Tiered co-residency:** Before evicting anything, `ModelBroker` checks `memctl.can_fit()`. Small pinned models (e.g., 4B–8B for `shiel:fast`, chat titles, greetings, and `scout` subagents) stay permanently co-resident alongside the flagship model whenever headroom permits.
5. **No router TOCTOU races:** When supervising `llama-server` in Router Mode, `LlamaRouterWorker` always passes `--no-models-autoload` so the Broker serializes all `POST /models/load` and `POST /models/unload` transitions under one lock.
6. **Swap, page cache, and hybrid-SSM safety:**
   - **Read-only weights (`--load-mode mmap`, never `mlock`):** Clean file-backed GGUF pages drop with zero swap write amplification and remain warm in the OS file cache (macOS UBC / Linux page cache) for 1–4s reloads. `validate_load_mode()` rejects `mlock`/`mmap+mlock` on switchable models.
   - **Anonymous state (KV caches, Python/ComfyUI heaps, checkpointed CUDA contexts):** On Linux, sleeping workers can evacuate VRAM via `cuda-checkpoint` (R570+) and proactively push host anonymous RAM to `zram`/NVMe swap via cgroup v2 `memory.reclaim` or `process_madvise(MADV_PAGEOUT)` (explicitly skipping file-backed `.gguf`/`.safetensors` VMAs).
   - **Hybrid SSM/recurrent models (`Qwen4-35B-A3B`):** Because `llama.cpp` disk slot restore currently drops in-RAM recurrent `slot.prompt.checkpoints`, `slot_save` is automatically forced `False` whenever `hybrid_ssm=True`. Full-attention `llama` models use `SlotCacheManager` (`--slot-save-path`, default 16 GB LRU cap).
7. **LLM ↔ Image Generation yield-and-batch:**
   - `shiel/image/imagegen.py` requests a GPU lease via `BrokerGpuClient` using `model_peak_gb()` before rendering.
   - If the image model fits alongside the active LLM (e.g., 64 GB Mac + Draw Things Krea 2 at 2.0 GB or WAI at 2.5 GB), the lease is co-resident (`exclusive=False`) with zero LLM disruption.
   - When contended, the Broker drains active LLM turns (already 0 when triggered by chat's `generate_image` tool), yields the LLM, and grants one batch lease for up to `gpu_batch_max_images` (4) / `gpu_batch_max_seconds` (180s).
   - On lease release, if an LLM request is waiting (`llm_waiting=True`), `imagegen.py` calls `free_engine()` immediately instead of waiting `idle_free_minutes` (15m). If no LLM is waiting, ComfyUI/MLX stays warm with a registered `reclaim_cb` / loopback `POST /api/internal/image/reclaim` hook so the next LLM turn reclaims it on demand without interrupting an active render.

## Configuration (`~/.config/shiel/models.json`)

Override path with `SHIEL_MODELS_CONFIG`. Optional — when absent, Shiel synthesizes a single-model registry from `stack.json`, `webui.json`, and `api-proxy.json`.

```json
{
  "models": {
    "qwen4-35b-a3b": {
      "name": "Qwen4 35B",
      "engine": "llama",
      "path": "~/models/Qwen4-35B-A3B-GGUF/UD-Q5_K_M/Qwen4-35B-A3B-UD-Q5_K_M-00001-of-00002.gguf",
      "mmproj": "~/models/Qwen4-35B-A3B-GGUF/mmproj-F16.gguf",
      "ctx": 262144,
      "parallel": 2,
      "load_mode": "mmap",
      "vision": true,
      "hybrid_ssm": true
    },
    "qwen3-4b": {
      "name": "Qwen3 4B",
      "engine": "llama",
      "path": "~/models/Qwen3-4B-Q4_K_M.gguf",
      "ctx": 32768,
      "parallel": 2,
      "pinned": true,
      "slot_save": true
    }
  },
  "aliases": {
    "shiel:default": "qwen4-35b-a3b",
    "shiel:fast": "qwen3-4b",
    "shiel:code": "qwen4-35b-a3b",
    "shiel:vision": "qwen4-35b-a3b"
  },
  "policy": {
    "min_residency_s": 20,
    "max_batch_window_s": 45,
    "max_wait_s": 60,
    "sleep_idle_s": 300,
    "yield_policy": "auto",
    "max_slot_cache_gb": 16,
    "use_llama_router": false
  }
}
```

## HTTP Routes

- **User-facing (`server.py`):** `GET /api/models`, `GET /api/config` (`models`, `multi_model`), `GET /api/code/models`, per-session `POST /api/code/sessions/<sid>/settings` (`model`).
- **Admin-only (`server.py`, forwarded to `api_proxy.py` `/api/runtime/*`):** `GET /api/runtime/status`, `POST /api/models/load`, `POST /api/models/unload`, `POST /api/models/sleep`, `POST /api/models/discover`, `PUT /api/models`.
- **Internal loopback (`api_proxy.py` & `server.py`, master API key only):** `POST /api/runtime/gpu/acquire`, `POST /api/runtime/gpu/release` (loopback-only `reclaim_url` validation), `POST /api/internal/image/reclaim`.

## Verification

Unit & integration coverage lives in:
- `tests/test_runtime_registry.py`
- `tests/test_runtime_memctl.py`
- `tests/test_runtime_engines.py`
- `tests/test_runtime_broker.py`
- `tests/test_api_proxy_broker.py`
- `tests/test_imagegen_gpu_yield.py`
- `tests/test_server_multimodel.py`
- `tests/test_code_multimodel.py`
