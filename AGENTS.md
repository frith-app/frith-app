# Agent & Contributor Guidelines

Before modifying any UI in `static/` or `desktop/ui/`, read [DESIGN.md](DESIGN.md).

## Tooltip Standard (Mandatory for All New Buttons)

1. **Icon-only buttons only:** Tooltips (`data-tooltip`) are **strictly for buttons that only have an icon** (no visible text label), such as `.icon-btn`, `.send`, `.arch-act`, `.code-repo-add`, `.stage-btn.icon-only`, `label.icon-btn`, and `.shape-opt`.
   - **Never** add `data-tooltip` or `title` to any button with a visible text label (`.btn`, `.pill`, `.drawer-item`, `.stage-btn` with text, etc.).
   - Buttons whose label is hidden at narrow widths (e.g. `#newChatTop`) are checked dynamically by `tooltip.js` (`isIconOnlyButton`) so the tooltip only appears when the label is hidden and a mouse is used.
2. **Short copy only:** Tooltip text must be a **single word or very short phrase (1–3 words)** describing the action (e.g. `"Refresh"`, `"Delete"`, `"Hide sidebar"`, `"Attach files"`).
   - Never use full sentences, instructions, shortcuts, or dynamic item titles/paths in `data-tooltip`.
   - Put full item-specific context in `aria-label` (e.g., `data-tooltip="Delete"` and `aria-label='Delete "Chat name"'`).
3. **Use `data-tooltip` (not `title`):**
   - Static markup: `<button class="icon-btn" aria-label="..." data-tooltip="Delete">`
   - Dynamic updates: `window.Tooltip?.set(btn, "Stop")`
   - Never use `title` for button tooltips.
4. **Disabled on mobile & touch screens:** Tooltips are suppressed via `@media (hover: none), (pointer: coarse)` in `static/tooltip.css` and touch-input tracking in `static/tooltip.js`.
5. **Surface tokens:** `.tooltip` in `static/tooltip.css` must use `--island` and `--on-island` (never undefined tokens).

## Verification

Run the test suite before committing:

```bash
python -m unittest discover tests -v
```

`tests/test_tooltips.py` checks tooltip token usage, mobile/touch suppression rules, and `data-tooltip` / `title` compliance across `static/` and `desktop/ui/`.
