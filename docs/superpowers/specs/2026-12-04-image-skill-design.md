# Image skill for Qwen chat

Qwen in chat could already draw one picture (`generate_image`) and find/add LoRAs. The image skill adds:

| Tool | What it does |
|---|---|
| `danbooru_prompt` | A plain description (any language) → a Danbooru-tag prompt. A short model call (no thinking, the spare llama.cpp slot) writes the tags; with internet on each tag is checked on Danbooru. |
| `queue_images` | Up to 8 tasks / 16 images per call go into the Image-mode queue; returns at once. A task gives `prompt` (tags) or `description` (tagged automatically). |
| `image_queue` | Status of the account's queue, or cancel by id / `all`. |
| `image_settings` | Read or change default size, steps, CFG, sampler, scheduler, negative, quality tags and LoRAs with weights (the same `settings.image` Image mode uses). |
| `remove_lora` | Takes a LoRA off the account's list and out of its defaults. |

## Decisions

- **Separate module** (`imageskill.py`), so `imagegen.py` keeps the engine, queue and Civitai; the only change there is recording the job id in each image's metadata.
- **Tag checking against Danbooru's API** (tags, aliases, autocomplete), cached in memory. Aliases are followed (`smiling → smile`), invented qualifiers dropped (`frieren_(frieren) → frieren`), bare names get Danbooru's qualifier when the autocomplete has it (`excalibur → excalibur_(fate/stay_night)`), close typos matched (ratio ≥ 0.82). Unknown tags are kept (CLIP still reads them) and reported. Tags the model marks as `keep_tags` (LoRA trigger words, the user's own tags) take only exact fixes, never fuzzy ones. Order: count tags, character, copyright, artist, general, meta. Output uses spaces and escapes brackets for ComfyUI.
- **Internet off** → no Danbooru calls; tags are written but not checked, and the result says so.
- **Uncensored**: the tag writer uses the reply's Uncensored adapter and drops the safe-for-work rule; SFW negative still follows the existing switch.
- **LoRA trigger words** are added automatically only for LoRAs a task names, not for the user's defaults.
- **Settings written from chat** reach an open Image mode through `Api.setSettings` on the live `tool_done` event only (replays of old chats don't re-apply them).
- **Chat cards**: tags card (Copy, Use in Image mode); a tile per queued picture, live from the image stream, and looked up in the gallery by job id once the queue has forgotten the job (`GET /api/image/job-images`).
- Not done: an Image-mode "tags from description" button, and a way to turn the skill off per chat.
