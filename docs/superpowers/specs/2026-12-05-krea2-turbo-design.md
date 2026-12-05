# Krea 2 Turbo for (uncensored) image generation

## Intent (user-stated)
A user asked for Krea 2 Turbo for NSFW image generation; set it up.

## Decisions (made autonomously, per the standing instruction)
- **Weights**: `mflux-community/krea-2-turbo-mflux-q4` (ungated mflux save of `krea/Krea-2-Turbo`, 15.8 GB) in
  `~/ComfyUI-Shared/models/mlx/krea2-turbo-q4`, plus a one-time 8-bit copy of its Qwen3-VL-4B text encoder in
  `text_encoder_8bit/` (`mlx_engine.py --krea-te8`). The Krea 2 Community License and its Acceptable Use Policy apply
  unchanged (see "License" below).
- **Engine**: the existing MLX engine (`mlx_engine.py`, mflux 0.24, which already ships Krea 2) now runs two
  architectures. A request names `arch` (`flux2` | `krea2`) and `model` (a folder in models/mlx); one model is in
  memory at a time and a request for the other drops it first. Old requests without `arch` still mean FLUX.2 klein.
- **Memory plan** (budget ~10–14 GB beside Qwen), measured at 1024²:
  | Phase | Peak | How |
  |---|---|---|
  | resident | 7.2 GB | 4-bit transformer + VAE |
  | encoding a new prompt | 11.7 GB | text encoder loaded alone, from the 8-bit copy (bf16: 14.8; quantizing bf16 on load: 18.3) |
  | sampling | 9.1 GB | |
  | VAE decode | ~10.6 GB | 256 px tiles (untiled: 21.7 GB; 512 px tiles: 14.5) |
  8-bit text-encoder embeddings: cosine 0.9998 to bf16 (per-token min 0.9989). Tiled vs untiled decode: mean
  difference 0.08/255, no visible seams.
- **Speed**: ~18–22 s/step at 1024² with nothing else on the GPU → 8 steps ≈ 2½–3 min per image; slower while Qwen
  or another render runs.
- **Web UI**: built-in model `krea2-turbo` (kind `krea2`, engine `mlx`): 8 steps, CFG 1 (no negative pass), sampler
  ER-SDE (or Euler: the two Krea 2 samplers mflux has), no scheduler choice, ~1 MP sizes, steps ≤ 16, CFG ≤ 5. The
  flux2-only checks became `DISTILLED_KINDS`. Prompts in plain sentences (Qwen's tools follow).
- **LoRAs**: new family `krea2` = Civitai base model "Krea 2" (there are many NSFW ones; LoRA and LoKR load through
  mflux, live on the quantized layers). Uncensored output comes from those: Krea tuned the base model against
  sexual content.
- **Prompt guard (Krea 2 only)**: `imagegen.prompt_refusal` refuses a prompt that puts sexual or nude terms
  together with minor terms (child, loli, teen, ages under 18, schoolgirl…), whatever the account's Uncensored
  setting. Only the positive prompt is checked. The user chose "Krea 2 only" over "all models". Krea 2's license
  requires deployers to filter for unlawful use.

## License
Krea 2 Community License + Acceptable Use Policy (https://www.krea.ai/krea-2-use-policy): it prohibits CSAM,
non-consensual intimate imagery of real people, deepfakes and impersonation, and "circumventing or removing any
safety measures" (item 8). That last one plausibly covers "filter bypass" LoRAs. Adult content as such is not
listed. Organizations above 50 seats need an enterprise license.

## Non-goals
Krea 2 on ComfyUI (ComfyUI supports it, but the weights would not fit beside Qwen), img2img / the depth ControlNet,
Krea 2 Raw, 2K renders.
