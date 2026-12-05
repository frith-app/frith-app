# Image models: choosing checkpoints, and FLUX.2 [klein] 9B

## Intent (user-stated)
1. Load and use different checkpoints for image generation.
2. Find the best-performing setup for FLUX.2 klein 9B on this Mac.

## Decisions (made autonomously, per the standing instruction)
- **Registry** (`imagegen.BUILTIN_MODELS` + `"models"` in `~/.config/qwen4/imagegen.json`): WAI-Illustrious and
  FLUX.2 klein 9B are built in. Any SDXL or SD 1.5 checkpoint dropped into `models/checkpoints` shows up too:
  its kind is read from the safetensors header (`conditioner.embedders.1.*` = SDXL,
  `cond_stage_model.transformer.*` = SD 1.5); anything else is ignored. Only models whose files exist are listed.
- **Per-account model, settings per model**: `settings.image.model` is the current model. Its values stay at the
  top level of `settings.image` (so older code and saved settings keep working; settings without `model` belong
  to WAI). The other models' values live in `settings.image.per_model`. Switching swaps them. The prompt,
  seed choice, SFW and count are shared.
- **LoRA families**: each LoRA's family comes from its Civitai base model (SDXL incl. Illustrious/NoobAI/Pony,
  SD 1.5, FLUX.2 klein 9B; LoRAs with no metadata are the old SDXL ones). A model only offers, accepts and
  searches its own family. Downloads accept any family some installed model can use.
- **Model-aware controls**: FLUX.2 has no scheduler choice (resolution-aware schedule), no quality tags, no
  SFW-by-negative (at CFG 1 there is no negative pass), steps ≤ 12, CFG ≤ 5. The negative prompt is marked
  "used only when CFG is above 1".
- **Qwen's tools follow the account's model**: plain-sentence prompts for FLUX.2 (queue_images uses the
  description as the prompt, no Danbooru step), tags for SDXL. image_settings can switch models.
- **FLUX.2 runs on MLX, not ComfyUI.** Memory beside Qwen decides it (llama-server holds 45–56 GB while in
  use). ComfyUI/PyTorch is fastest per step (12.2 s, fp16 + GPU text encoder) but needs ~26 GB. That evicted
  Qwen in testing and made both crawl. mflux with the transformer re-quantized to 4-bit runs at 14.1 s/step in
  ~5 GB, and the 8-bit Qwen3 text encoder is loaded only to encode a prompt. Full table:
  `~/ComfyUI-Installs/README-qwen-image.md`.
- **Engine**: `mlx_engine.py` (own venv, launchd `local.mlx.engine`, 127.0.0.1:8190), NDJSON streaming with
  phases, progress, latent→RGB previews from the x0 estimate, cancel, warm, free. imagegen's single queue
  feeds both engines; switching models frees the other engine, and the idle timer frees whichever holds a model.

## Non-goals
Downloading checkpoints from Civitai in the app, img2img/edit (Klein supports it; not wired), FLUX.2 4B,
running ComfyUI and MLX models at the same time.

## Known limits
- While Qwen is generating, the GPU is shared: FLUX.2 steps take ~22–27 s instead of 14.
- A new prompt briefly peaks at ~14 GB (encoder + transformer, ~4 s). Re-rolls use cached embeddings.
- A LoRA change reloads the model (~8 s).
