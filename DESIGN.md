# Shiel Design System

Shiel is a private, self-hosted AI workspace (Chat, Image, and Code modes, plus `/admin`, `/setup`, and OAuth callback pages) built with plain HTML, CSS, and JavaScript in `static/` with no build step. The single source of truth for all design tokens, base styles, and shared components is `static/shiel.css`, which every page links first.

---

## 1. Design World & Core Principles

1. **Tiles on a black ground.** The viewport (`html`, `body`) is always a dark field (`--ground`). Working surfaces are rounded **tiles** (`--r-tile: 20px`) separated from each other and from the window edge by a uniform narrow gutter (`--gap: 6px`). Hierarchy comes from surface tone and the gutter, not borders or drop shadows:
   - `--tile`: main working surface (`#F3F3F2` light / `#161617` dark).
   - `--tile-2`: receding surface (`#E6E6E4` light / `#0F0F10` dark) — sidebar `.drawer`, Image `.queue`, Setup `.steps` and `.side`.
   - `--raised`: elements sitting on a tile (`#FFFFFF` light / `#232325` dark) — composer `.box`, user `.bubble`, `.pop` popovers, selected list rows, approval cards (`.approve`, `.code-card`), active Settings rail items, and selected Setup choice rows.
   - `--sunk`: wells cut into a tile (`#E8E8E6` light / `#0B0B0C` dark) — `.thinking .thoughts`, `.step-args`, `.tag-step`, and media thumbnail wells.
   - `--stage`: always-dark surface in both themes (`#121213` light / `#0A0A0B` dark, text `--on-stage`) — code blocks, Code command/output (`.code-run`) and diffs (`.code-diff`), Image Create `.stage`, video players (`.vplayer`), Admin hero chart/running-now panels (`.tile.stage`), and Setup install logs (`.log`).
   - `--island`: floating notice/toast/tooltip surface (`#0A0A0B` light / `#2A2A2D` dark, text `--on-island`) — `.toast`, `.notice`, and Admin `.tooltip`.
2. **Navigation lives on the ground.** The top strip (`--bar-h: 3rem`) is not a tile. Brand identity, mode/tab switchers, model status, and ground controls sit directly on `--ground` in `--on-ground` / `--on-ground-muted`. Selected items and primary actions on the ground are **light pills in both themes** (`--ground-pill: #F2F2F0`, text `--ground-ink: #0C0C0D`): `.segmented.on-ground`, `.btn-ground`, `.btn-ground-quiet`, `.tag.on-ground`, `.modes .mode-pill`, and Admin `.tabs a[aria-current="page"]`.
3. **No card-in-card nesting.** Inside a tile, divide sections using spacing (`--s*`) and hairlines (`--line`), not nested bordered boxes.
4. **Monochrome-first; color is strictly functional.**
   - Primary actions inside tiles use the inverse of the tile (`--inv` / `--on-inv`).
   - **Cobalt** (`--accent`, `--accent-text`, `--accent-soft`, `--accent-on-ground`): links, focus rings, text selection, active toggles/switches/pills, progress bars, unread marks, and primary chart series.
   - **Signal orange** (`--signal`, `--signal-text`, `--signal-soft`, `--signal-on-ground`): "needs your attention" states (approval prompts, waiting dots), warnings, and Code mode's Full access (`.spicy`). Unfiltered is a plain profile name, not a warning: no signal colour, no dot.
   - **Green** (`--ok`, `--ok-dot`, `--ok-soft`): ok / online / completed / diff additions only.
   - **Red** (`--danger`, `--danger-soft`, `--syn-del`): destructive actions and errors only.
   - *(One authored brand exception: Setup's `done` step turns `.pane` into a cobalt poster tile using `--accent` and white `--on-accent` text.)*
5. **The lit doorway.** Shiel's mark is a doorway. The dawn gradient (`--dawn` / `--dawn-h`) is reserved exclusively for the brand artwork (`shiel-glyph-dark.svg`, `shiel-mark-light.svg`, `shiel-mark-dark.svg`) and live "Shiel is present / working right now" indicators: `.door` (`.door.live`), streaming reply cursor (`.body.pending::after`), running `.act-mark` / `.act-dot`, Image `.stage-bar` / `.q-bar`, and `.live-text` sweep. Never use the dawn gradient on buttons, headings, or decorative surfaces.

---

## 2. Typography

### Font Voices & Rules

| Token | Stack / Source | Role |
|---|---|---|
| `--font-display` | `"Uncut Sans", "Inter", ui-sans-serif, system-ui, -apple-system, "Helvetica Neue", Arial, "PingFang SC", "Hiragino Sans", "Noto Sans CJK SC", sans-serif` (`vendor/uncut-sans/UncutSans-Variable.woff2`, weights `300–700`, `normal` only) | Titles, headings, hero lines, empty-state headlines, reply `h1`/`h2`, and standalone `.figure` numbers **≥ 20px (`--t-lg`)**. **Never italicise.** |
| `--font` | `"Inter", ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, "PingFang SC", "Hiragino Sans", "Noto Sans CJK SC", sans-serif` (`vendor/inter-4.1/InterVariable.woff2` + `InterVariable-Italic.woff2`, weights `100–900`) | All body copy, UI labels, buttons, inputs, chips, tags, tables, captions, reply `h3`/`h4`, and any heading `< 20px`. |
| `--mono` | `ui-monospace, "SF Mono", "JetBrains Mono", Menlo, Consolas, monospace` | Code blocks, inline code, file paths, branch names, keys, commands, and logs only. Never decorative. |
| `--font-serif` | `"Iowan Old Style", "Charter", "Bitstream Charter", "Source Serif 4", Georgia, serif` | Optional assistant-reply reading font when `:root[data-font="serif"]` is active (`--reply-font`). |

- **Automatic vs. explicit voice switching:** `shiel.css` sets `font-family: var(--font-display)` and `font-variant-numeric: lining-nums proportional-nums` on `h1, h2, h3, .display, .title, .heading, .figure`. If you render large text (`≥ 20px`) on another selector, apply `var(--font-display)` explicitly; if you use `h1`–`h3` below `20px` (e.g., reply `h3`, Settings subheadings, Welcome list row titles, Admin `.strip h1`), explicitly set `font-family: var(--font)`.
- **Two-tone headlines:** `.display .dim` and `.title .dim` render the second phrase at the same size in `--muted` (e.g., `Settings <span class="dim">Appearance</span>`).
- **Stylistic sets (`@font-feature-values`) — NEVER use `font-feature-settings`:**
  `shiel.css` binds stylistic sets per typeface:
  ```css
  @font-feature-values "Uncut Sans" { @styleset { plain-one: 5; } } /* footless 1 */
  @font-feature-values "Inter"      { @styleset { round-quotes: 3; } }
  *, *::before, *::after { font-variant-alternates: styleset(plain-one, round-quotes) !important; }
  ```
  **Hard ban on `font-feature-settings: "ss05"` (or any `ss01`–`ss20`):** `font-feature-settings` inherits blindly into child elements regardless of font family, and Inter's `ss05` turns letters into circled glyphs.
- **Numeric figures (`proportional-nums` vs. `tabular-nums`):**
  - **NEVER use `tabular-nums` on Uncut Sans:** Uncut Sans's tabular figures lack the plain `1` and space widely like a typewriter. Big standalone numbers (`.figure`, Admin `.kpi .value`, `.work-group h3 .n`) stay in Uncut Sans with `lining-nums proportional-nums`.
  - Numbers that align in tables, columns, timestamps, counters, or tick in place (`time`, `.num`, `.tnum`, units like `.kpi .unit`) must be **Inter** (`var(--font)`) with `font-variant-numeric: tabular-nums`. In prose markdown tables (`chat.css`), only `.al-right` and `.al-center` cells get `tabular-nums` so prose columns avoid widened hyphens.
- **Monospace ligatures & the `font:` shorthand pitfall:**
  `shiel.css` sets `code, kbd, pre, samp { font-family: var(--mono); font-variant-ligatures: none; }` so operators like `===`, `!==`, and `=>` remain distinct characters.
  **CSS pitfall:** The CSS `font:` shorthand (for example, `font: 400 var(--t-sm)/1.6 var(--mono);`) resets all omitted font sub-properties—including `font-variant-ligatures`—to `normal`. Even if `font-variant-ligatures: none` was inherited or declared earlier on the rule (such as `.body pre code { font: inherit; }` overriding `code`, or `font:` appearing after `font-variant-ligatures: none`), the `font:` shorthand silently re-enables ligatures. Always declare `font-variant-ligatures: none` *after* any `font:` shorthand on `--mono` code, terminal output, diff, and log rules—or set `font-family`, `font-size`, `font-weight`, and `line-height` as separate properties.

### Type Scale & Tracking (`static/shiel.css`)

| Token | Size | Tracking Token | Value | Typical Use |
|---|---|---|---|---|
| `--t-xs` | `0.75rem` (12px) | `0` (mono/badges) or `--track-body` | `-0.008em` | Captions, table heads, group labels, tags, chips |
| `--t-sm` | `0.8125rem` (13px) | `--track-body` / `-.006em` (buttons) | `-0.008em` | Secondary UI, buttons, pills, hints, `.small`, `.label`, `.note` |
| `--t-base` | `0.9375rem` (15px) | `--track-body` | `-0.008em` | Default UI body, inputs, list rows |
| `--t-md` | `1.0625rem` (17px) | `--track-md` | `-0.014em` | Reading text (`--reply-size` default), leads, composer textarea |
| `--t-lg` | `1.25rem` (20px) | `--track-lg` | `-0.012em` | Section headings (`.heading`), small-screen view titles |
| `--t-xl` | `1.625rem` (26px) | `--track-xl` | `-0.022em` | Standard view titles (`.title`), medium viewports |
| `--t-2xl` | `2.25rem` (36px) | `--track-display` / `--track-xl` (`.figure`) | `-0.03em` / `-0.022em` | Display headlines (`.display`), wide-screen view titles, `.figure` |
| `--t-3xl` | `3.25rem` (52px) | `--track-display` | `-0.03em` | Hero display (`.display.hero`: `clamp(var(--t-2xl), 6vw, var(--t-3xl))`, `line-height: 1`) |

- **Reading preferences (`Settings → Appearance`):** `--reply-font` defaults to `var(--font)` (`:root[data-font="serif"]` swaps to `var(--font-serif)`). `--reply-size` defaults to `var(--t-md)` (`:root[data-size="s"]` = `var(--t-base)`, `:root[data-size="l"]` = `1.1875rem` / 19px). Reading measure is `--col: 38rem` (~72ch at 17px). Tracking must never be tighter than `-0.04em`.
- **Responsive view-title scaling:** View titles step down across breakpoints rather than wrapping awkwardly:
  - **Settings (`settings.css`):** `@container settings (min-width: 60rem)` uses `--t-2xl` (`line-height: 1.25`, `--track-display`); default container uses `--t-xl` (`1.25`, `--track-xl`); `@container settings (max-width: 43.99rem)` drops to `--t-lg` (`--track-lg`) and hides `.dim`.
  - **Admin (`admin.css`):** `@media (min-width: 1100px)` promotes `.head .title` to `--t-2xl`; default uses `.title` (`--t-xl`); `@media (max-width: 700px)` drops to `--t-lg`.
  - **Connectors (`connectors.css`):** `.cx-head .title` uses `--t-xl`, dropping to `--t-lg` at `@media (max-width: 860px)`.
  - **Setup (`setup.css`):** `.display` steps from `--t-2xl` to `--t-xl` (`line-height: 1.08`), and `.display.hero` steps to `--t-2xl` at `@media (max-width: 760px)`.

---

## 3. Color Tokens & Theming

### Dual Theme Mechanism

`shiel.css` applies themes through two matching selectors so explicit overrides (`light` / `dark`) and `"system"` preference work identically without FOUC:

- Light defaults live on `:root` (`color-scheme: light`).
- Dark values live in both `:root[data-theme="dark"]` and `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { ... } }` (`color-scheme: dark`).
- `app.js` (`applyDisplay()`) updates `document.documentElement.dataset.theme`, `dataset.resolvedTheme`, `dataset.font`, `dataset.size`, and syncs `<meta name="theme-color">` (`#0A0A0B` light, `#000000` dark).
- Brand marks inside tiles toggle via `.brand-light` / `.brand-dark` (defined in `shiel.css`); artwork on `--ground` uses dark-surface SVGs (`shiel-glyph-dark.svg`) directly without those classes.
- Never write theme-specific rules in a surface stylesheet unless unavoidable; if unavoidable, cover both `:root[data-theme="dark"]` and `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) }`. Never hard-code hex values in surface stylesheets (only `#000` / `#fff` inside media overlays and lightboxes).

### Complete Color & Effect Tokens (`static/shiel.css`)

| Category | Token | Light (`:root`) | Dark (`[data-theme="dark"]` / `prefers-color-scheme: dark`) | Role |
|---|---|---|---|---|
| Ground | `--ground` | `#0A0A0B` | `#000000` | Window background & gutter |
| Ground | `--on-ground` | `#F2F2F0` | `#F2F2F0` | Primary text/icons on ground |
| Ground | `--on-ground-muted` | `#9A9AA1` | `#8E8E95` | Secondary text/icons on ground |
| Ground | `--ground-fill` | `rgb(255 255 255 / .09)` | *(unchanged)* | Resting/hover fill on ground |
| Ground | `--ground-fill-2` | `rgb(255 255 255 / .16)` | *(unchanged)* | Stronger hover fill on ground |
| Ground | `--ground-pill` | `#F2F2F0` | *(unchanged)* | Selected mode/tab/action pill on ground |
| Ground | `--ground-ink` | `#0C0C0D` | *(unchanged)* | Ink on `--ground-pill` |
| Ground | `--signal-on-ground` | `#FF8A5C` | *(unchanged)* | Signal orange legible on black |
| Ground | `--accent-on-ground` | `#7F9BFF` | *(unchanged)* | Cobalt legible on black / stage |
| Tiles | `--tile` | `#F3F3F2` | `#161617` | Main working tile |
| Tiles | `--tile-2` | `#E6E6E4` | `#0F0F10` | Receding tile (drawer, queue, steps, plan) |
| Tiles | `--raised` | `#FFFFFF` | `#232325` | Raised surfaces on a tile |
| Tiles | `--sunk` | `#E8E8E6` | `#0B0B0C` | Wells cut into a tile |
| Tiles | `--thumb` | `#FFFFFF` | `#3A3A3E` | Active `.segmented` thumb |
| Stage | `--stage` | `#121213` | `#0A0A0B` | Always-dark tile (code, diffs, media stage) |
| Stage | `--on-stage` | `#EDEDEB` | `#EDEDEB` | Primary ink on `--stage` |
| Stage | `--on-stage-muted` | `#8E8E95` | `#8E8E95` | Secondary ink on `--stage` |
| Stage | `--stage-fill` | `rgb(255 255 255 / .08)` | *(unchanged)* | Subtle fill on `--stage` |
| Stage | `--stage-line` | `rgb(255 255 255 / .13)` | *(unchanged)* | Hairline on `--stage` |
| Overlays | `--scrim` | `rgb(0 0 0 / .55)` | *(unchanged)* | Backdrop behind dialogs & phone drawer |
| Overlays | `--island` | `#0A0A0B` | `#2A2A2D` | Floating `.toast`, `.notice`, `.tooltip` |
| Overlays | `--on-island` | `#F2F2F0` | `#F2F2F0` | Primary ink on `--island` |
| Overlays | `--on-island-muted` | `#A2A2A9` | `#B0B0B6` | Muted ink on `--island` |
| Fills | `--fill-1` | `rgb(0 0 0 / .05)` | `rgb(255 255 255 / .06)` | Resting control / subtle hover fill |
| Fills | `--fill-2` | `rgb(0 0 0 / .085)` | `rgb(255 255 255 / .1)` | Hover fill |
| Fills | `--fill-3` | `rgb(0 0 0 / .14)` | `rgb(255 255 255 / .16)` | Switch track, scrollbar thumb, slider track |
| Ink | `--ink` | `#0C0C0D` | `#F3F3F1` | Primary text |
| Ink | `--ink-2` | `#47474C` | `#C4C4C8` | Secondary readable body text |
| Ink | `--muted` | `#5A5A60` | `#909097` | Quietest readable text (`≥ 4.5:1`) |
| Ink | `--faint` | `#A3A3A9` | `#5E5E64` | Decoration & disabled glyphs only |
| Hairlines | `--line` | `rgb(0 0 0 / .09)` | `rgb(255 255 255 / .09)` | Section & list row hairlines |
| Hairlines | `--line-2` | `rgb(0 0 0 / .17)` | `rgb(255 255 255 / .17)` | Stronger hairlines & outlines |
| Inverse | `--inv` | `#0C0C0D` | `#F3F3F1` | Primary action fill inside tiles |
| Inverse | `--on-inv` | `#F5F5F3` | `#0C0C0D` | Text on `--inv` |
| Cobalt | `--accent` | `#1D4AF2` | `#4165FF` | Focus ring, active switch, progress, cobalt fill |
| Cobalt | `--on-accent` | `#FFFFFF` | `#FFFFFF` | Text on `--accent` |
| Cobalt | `--accent-text` | `#1A41D6` | `#8EA6FF` | Links & cobalt text/labels on tiles |
| Cobalt | `--accent-soft` | `rgb(29 74 242 / .1)` | `rgb(77 111 255 / .18)` | Soft cobalt tint (active pills, focus glow) |
| Signal | `--signal` | `#E8470F` | `#FF6A33` | Attention dot / active filter-off switch |
| Signal | `--signal-text` | `#B5360A` | `#FF8A5C` | Attention labels |
| Signal | `--signal-soft` | `rgb(232 71 15 / .11)` | `rgb(255 106 51 / .15)` | Warning banner / Full access pill bg |
| Ok | `--ok` | `#08784A` | `#57D28F` | Ok / done / online text & checkmarks |
| Ok | `--ok-dot` | `#17B26A` | `#2FD27B` | Live green status dot |
| Ok | `--ok-soft` | `rgb(23 178 106 / .13)` | `rgb(47 210 123 / .14)` | Positive tag / ok notice bg |
| Danger | `--danger` | `#C9281C` | `#FF6B60` | Destructive text / error fill (`.toast.error` text is `#fff` light / `#1A0705` dark) |
| Danger | `--danger-soft` | `rgb(201 40 28 / .09)` | `rgb(255 107 96 / .13)` | Error block & `.btn-danger` bg |
| Shadows | `--shadow-raise` | `0 1px 2px rgb(0 0 0 / .06), 0 0 0 1px rgb(0 0 0 / .03)` | `0 1px 2px rgb(0 0 0 / .4), 0 0 0 1px rgb(255 255 255 / .05)` | Composer, active rows, `.segmented` thumb |
| Shadows | `--shadow-pop` | `0 14px 36px -10px rgb(0 0 0 / .24), 0 3px 8px -2px rgb(0 0 0 / .1), 0 0 0 1px rgb(0 0 0 / .05)` | `0 18px 44px -10px rgb(0 0 0 / .7), 0 4px 10px -2px rgb(0 0 0 / .5), 0 0 0 1px rgb(255 255 255 / .08)` | Popovers, floating notices, `.toast`, `.tooltip` |

- **Syntax & Dawn Tokens (theme-invariant):**
  - Syntax on `--stage`: `--syn-kw: #8FA8FF`, `--syn-str: #6FD6A2`, `--syn-num: #FF9A62`, `--syn-fn: #C3B2FF`, `--syn-com: #74747B`, `--syn-attr: #62CDE0`, `--syn-add: #6FD6A2`, `--syn-del: #FF8E84`.
  - Dawn: `--dawn: linear-gradient(180deg, #56A3FB 0%, #9FB8FA 26%, #D6CAEB 47%, #EFD2D9 62%, #F9CDBE 80%, #EBB495 100%)` and `--dawn-h` (`90deg`).
  - Legacy safety-net aliases (`--paper`, `--rule`, `--accent-ink`, `--code-bg`, `--sans`, `--serif`, `--warn`, `--radius-box`) exist in `shiel.css` only for unmigrated code; never use them in new CSS.

### Data-Visualization Palette (Hue Wheel + Error)

Categorical charts, the side-panel context grid, and resource bars share one hue wheel (see "Categorical Hue Wheel" below). Error stays red (`--series-error`); signal orange and green keep their status meanings in UI chrome:

- **Admin (`static/admin.css`):**
  - `--series-1..5` are wheel steps 1, 2, 3, 5 and 8 (blue, violet, magenta, amber, teal), with lightness set so each holds ≥ 3:1 on both `--tile` and `--stage`. The same tokens serve light tiles, the dark hero, and the tooltip, so a source keeps one colour everywhere.
  - Coral (wheel step 4) is skipped so no series reads as the error red.
  - `--series-error`: `var(--danger)` (on `.tile.stage` and `.tooltip`: `var(--syn-del)`)
  - Surface-local chart tokens (`.tile` vs `.tile.stage`): `--c-ink`, `--c-ink-2`, `--c-muted`, `--c-line`, `--c-line-2`, `--c-fill`, `--c-one`, `--accent-bar`.
- **Setup memory plan (`static/setup.css`):**
  - `--seg-chat: var(--accent)` (chat model weights)
  - `--seg-kv: var(--accent-on-ground)` (context / KV cache)
  - `--seg-img: var(--ink)` (image model)
  - `--seg-sys: color-mix(in srgb, var(--ink) 40%, var(--tile-2))` (system / OS overhead)
  - `--seg-track: var(--fill-2)` (free memory track)
  - Over-budget segment: `var(--danger)` (`.track .over`).

### Contrast Floors

- **Body & placeholder text:** `≥ 4.5:1` in both themes. `--muted` is the quietest text color allowed (calibrated to clear 4.5:1 even over `--fill-2` on `--tile-2`).
- **Large text, meaningful UI glyphs, & chart series:** `≥ 3:1` in both themes.
- **`--faint`:** decoration and disabled glyphs only—never readable body, label, or hint text.

---

## 4. Layout, Shell Contract & Z-Index Ladder

### Spacing & Concentric Radii

- **4px spacing scale:** `--s1` (`0.25rem` / 4px), `--s2` (`0.5rem` / 8px), `--s3` (`0.75rem` / 12px), `--s4` (`1rem` / 16px), `--s5` (`1.25rem` / 20px), `--s6` (`1.5rem` / 24px), `--s8` (`2rem` / 32px), `--s10` (`2.5rem` / 40px), `--s12` (`3rem` / 48px), `--s16` (`4rem` / 64px).
- **Agent actions (Chat and Code):** tool steps and thought rows are `--step-h` (`1.5rem`) tall and stack with no gap, including across Code's separate messages; a run of them sits `--s3` from the reply text. Two or more in a row (steps, thoughts, subagents) fold into one `.step-group` line, closed until opened (`static/steps.js`); only the reply's words and generated images split a run. A group waiting on the person says so in signal orange, and opens itself only when the question is inside it (Chat's connector approvals; Code asks in the card above the message box). Phones keep `2.5rem` rows for touch.
- **Layout tokens:** `--gap: 6px`, `--bar-h: 3rem`, `--col: 38rem`, `--drawer: 17.5rem`. Keep spacing tight inside groups, generous between groups, and larger above a heading than below it.
- **Radius scale:** `--r-tile: 20px`, `--r-card: 14px`, `--r-ctl: 10px`, `--r-sm: 6px`, `--r-pill: 999px`.
- **Concentric rule (`inner = outer - padding`):**
  - Drawer & Setup step padding: `calc(var(--r-tile) - var(--r-ctl))` (`10px`) around `10px`-radius list rows.
  - Gallery hover captions (`.gal-cap`): `calc(var(--r-card) - var(--s2))`.
  - Slash menu rows (`.slash-item`): `calc(var(--r-card) - .375rem)`.
  - Phone slide-out drawer (`.drawer`): `border: var(--gap) solid transparent` with `border-radius: calc(var(--r-tile) + var(--gap))` and `background-clip: padding-box`.

### Desktop vs. Phone (`≤ 860px`) Shell Contract & Safe Areas

- **Desktop (`≥ 861px`):**
  - `.shell` (`static/app.css`) is a locked `100dvh` (`--app-h`) CSS grid (`grid-template-columns: var(--drawer) minmax(0, 1fr)`, `grid-template-rows: var(--bar-h) minmax(0, 1fr)`, `column-gap: var(--gap)`), padded by `env(safe-area-inset-top)` and `calc(var(--gap) + env(safe-area-inset-{right,bottom,left}))`.
  - `.topbar` spans the top strip on `--ground` (brand over drawer; `.modes`, `.model` status, and `#newChatTop` over `.main`).
  - `.drawer` sits in the left column as a receding `--tile-2` (hidden on desktop in Image mode so `.main` spans full width).
  - `.view` inside `.main` is a transparent flex column (`gap: var(--gap)`). **Each view draws its own tile(s):** `#view-chat`, `#view-code`, and `#view-settings` draw one `--tile`; `#view-image` draws multiple tiles (`img-controls | stage | queue` in Create, Gallery on ground, LoRAs as one tile).
- **Phone (`≤ 860px`):**
  - `.shell` collapses to one column (`minmax(0, 1fr)`). `.topbar` centers `.modes` between `#openDrawer` and `.model` + `#newChatTop`, hiding `.brand` and model labels.
  - **Split tiles in Chat & Code:** `:is(#view-chat, #view-code)` drops its tile fill (`background: none; border-radius: 0; gap: var(--gap)`), turning `.thread` into its own `--tile` and `.composer` into a separate `--raised` `--r-tile` tile beneath it separated by `--gap`.
  - **Slide-out drawer & safe areas:** `.drawer` becomes `position: absolute` (`width: min(88vw, 21rem)`) inset by safe areas with a transparent `--gap` border so `translateX(-100%)` slides it completely off-screen while the top strip and main view move right by the same width. The `.scrim` moves with the page and dims it in step with the drawer (note `.scrim` uses `position: absolute`, never `fixed`, to avoid iOS Safari status-bar tinting). Safe areas always expose `--ground`; when `.kb-open` is active on `.shell`, bottom padding collapses to `var(--gap)`.

### Z-Index Ladder

| `z-index` | Layer / Elements | Where |
|---|---|---|
| `-1` | `.mode-pill` sliding indicator inside `.modes` (`isolation: isolate`) | `app.css` |
| `0–5` | Base tiles & in-tile overlays: sticky first table col / `.att-x` / `.lb-btn` (`1`), desktop `.composer` (`2`), Chat/Code `.drop-hint` (`5`) | `admin.css`, `chat.css` |
| `10` | Sticky bars inside tiles & ground strip: `.set-head`, `.set-nav`, `.code-session`, `.ctl-foot`, `.cx-top`, Admin `.strip` | `settings.css`, `code.css`, `image.css`, `connectors.css`, `admin.css` |
| `20` | Setup mobile fixed bottom `.step-nav` (`≤ 760px`) | `setup.css` |
| `38` | Floating `.notices:not(.docked)` pushed behind `.scrim` when phone drawer is open (`body:has(.drawer.open)`) | `app.css` |
| `39` | `.scrim` behind open phone `.drawer` | `app.css` |
| `40` | Phone slide-out `.drawer` (`≤ 860px`) | `app.css` |
| `50` | Popovers, floating menus, and tooltips (`.slash-menu`, Admin `.tooltip`) | `connectors.css`, `admin.css` |
| `70` | Fullscreen modals & lightboxes (`.cx` Connectors dialog, `.img-lightbox`; native `<dialog>` elements `.lightbox` and `.welcome` enter top layer) | `connectors.css`, `image.css`, `chat.css`, `welcome.css` |
| `80` | Floating `.notices:not(.docked)` pinned under top strip (hidden while any lightbox is open) | `app.css` |
| `90` | `.toast` (lifted `calc(env(safe-area-inset-bottom) + 7rem)` on phones `≤ 860px` to clear the composer) | `shiel.css` |
| `400` | App-wide icon-only button `.tooltip` (appended inside `dialog:modal` or `body`) | `tooltip.css`, `tooltip.js` |

---

## 5. Shared Components & Icon Voice (`static/shiel.css`)

Do not redefine these classes in surface stylesheets; use them directly or add surface-scoped modifiers:

- **Buttons:**
  - `.btn`, `.btn-quiet`: `--fill-1` pill (`min-height: 2.25rem`, `padding: 0 1rem`, `--t-sm`, weight `500`, `scale(.975)` on `:active`).
  - `.btn-primary` (`.btn.primary`): `--inv` fill / `--on-inv` text.
  - `.btn-accent`: `--accent` fill / `--on-accent` text.
  - `.btn-danger` (`.btn.danger`): `--danger-soft` fill / `--danger` text.
  - Modifiers & groups: `.small` (`min-height: 1.875rem`, `--t-xs`), `.btn-row` (`flex-wrap: wrap`, `gap: var(--s2)`).
  - Ground buttons: `.btn-ground` (`--ground-pill` / `--ground-ink`, `min-height: 2.75rem`, `--t-base`, weight `600`) and `.btn-ground-quiet` (transparent / `--on-ground-muted`, hover `--ground-fill`).
  - `.icon-btn`: `2.25rem × 2.25rem` circular button (use `.on-ground .icon-btn` or `.icon-btn.on-ground` on dark ground/stage surfaces).
- **Pills, Chips, Tags:**
  - `.pill`: compact interactive control (`min-height: 2rem`, `--r-pill`, `--fill-1`, `.lbl` for quiet prefixes, borderless `<select>`). `.pill[aria-pressed="true"]` / `.pill.on` turns cobalt (`--accent-soft` / `--accent-text`).
  - `.chip`: compact link-like reference (`min-height: 1.75rem`, `--r-pill`, `--t-xs`).
  - `.tag`: static label (`--r-sm`, `--t-xs`) with `.accent`, `.signal` / `.warn`, `.ok`, `.danger`, plus `.on-ground` (`.on-ground.signal`, `.on-ground.accent`).
- **Forms, Selects & Horizontal Fades:**
  - `.field`, `.field-label`, `.field-hint`, `.field.error`, `.input` (`min-height: 2.5rem`, `--r-ctl`, `--fill-1`; focus transitions to `--raised` with `border-color: var(--accent)` and `0 0 0 3px var(--accent-soft)`).
  - **Selects & `background-color` pitfall:** `.field select` and `select.input` draw their caret via `background-image: var(--chevron)` (use `var(--chevron-on-ground)` on `--ground`, as in `setup.css` `.proto-pick select`). Always animate/style hover and focus background changes with `background-color`—never the `background:` shorthand—or `background-image` will be wiped out.
  - **Coarse-pointer anti-zoom:** `@media (pointer: coarse)` sets `font-size: 1rem` (16px) on `.input, .field input, .field textarea, .field select` (and `app.js` adds `maximum-scale=1` on iOS) so Safari does not zoom on focus.
  - **`.scroll-x`:** horizontally scrolling row (`overflow-x: auto`, hidden scrollbars) with masked edge fades (`--fade-l`, `--fade-r`). JS toggles `.scrolled` (`scrollLeft > threshold`) and `.at-end` (at right edge) to control both edge fades.
- **Segmented Controls, Switches & Copy Rows:**
  - `.segmented`: wraps `<label><input type="radio"><span>` or `<button aria-current|aria-pressed|aria-selected|aria-checked="true"|.on>` in `--fill-1` pill track (`padding: 3px`, active thumb `--thumb` + `--shadow-raise`). `.segmented.on-ground` uses `--ground-fill` + `--ground-pill` / `--ground-ink`.
  - `.switch` (`<input type="checkbox" class="switch">`), `.switch-row`, `.switch-text`: `2.5rem × 1.5rem` pill track (`--fill-3` -> `--accent` when checked) with sliding white circle.
  - `.copy-row`, `.copy-value`, `.copy-value.masked`: monospace key/URL/command row paired with action buttons.
- **State Indicators & Toasts:**
  - `.door` (`.sm`, `.live`, `.off`, `.warn`), `.live-text` (`.on-stage` / inside `.tile.stage` / `.on-ground`), `.skeleton`, `.toast` (`.error`, `.toast-action`).
- **Inline SVG Icon Voice:**
  - Inline `<svg viewBox="0 0 24 24" aria-hidden="true">` with `fill: none`, `stroke: currentColor`, `stroke-width: 1.75`, `stroke-linecap: round`, `stroke-linejoin: round`.
  - Shared buttons/pills/chips size icons to `1.125rem` (`shiel.css`), while `app.css` sets a `:where(svg[viewBox="0 0 24 24"])` default of `1.25rem`. Keep one stroke voice; never use emoji or Unicode glyphs as icons.
- **Tooltips (`static/tooltip.js`, `static/tooltip.css`):**
  - **Icon-only buttons only:** Tooltips apply exclusively to buttons that render only an icon/graphic and have **no visible text label** (e.g., `.icon-btn`, `.send`, `.arch-act`, `.code-repo-add`, `.stage-btn.icon-only`, `label.icon-btn`, `.shape-opt`). **Never** add tooltips to buttons with visible text labels (`.btn`, `.pill`, `.drawer-item`, `.stage-btn` with text, etc.) or to non-button elements.
  - **Single word or very short phrase:** Use 1–3 words (max ~24 characters) describing the action (`"Refresh"`, `"Delete"`, `"Hide sidebar"`, `"Attach files"`). Never write full sentences, explanations, shortcuts, or dynamic item names/paths in tooltips; put full item-specific context in `aria-label` (e.g., `data-tooltip="Delete"` with `aria-label='Delete "Chat title"'`).
  - **Contract (`data-tooltip` + `Tooltip.set`):** Declare button tooltips via `data-tooltip="..."` in HTML/JS and update dynamic ones with `window.Tooltip?.set(el, text)` (never `title="..."` on buttons). `tooltip.js` enforces `Tooltip.isIconOnlyButton(el)` at runtime, strips `title` on buttons so native OS tooltips never appear, and auto-fills `aria-label` if omitted.
  - **Disabled on mobile & touch screens:** `@media (hover: none), (pointer: coarse)` in `tooltip.css` and touch-input guards in `tooltip.js` suppress all tooltips on phones, tablets, and touch interactions.
  - **Surface tokens:** `.tooltip` uses `--island` / `--on-island` with `--shadow-pop` (never undefined tokens like `--bg`). Enforce compliance via `tests/test_tooltips.py`.

---

## 6. Surface Map

| File | Surface / Scope | Tile Composition & Role |
|---|---|---|
| `static/shiel.css` | All pages (`index.html`, `admin.html`, `setup.html`, `oauth-done.html`) | Design tokens (light + dark), font faces & `@font-feature-values`, base/scrollbar/focus resets, typography classes, `.tile`/`.pop`, shared components, `.toast`, reduced motion. |
| `static/tooltip.css`, `static/tooltip.js` | App shell (`index.html`) | Icon-only button tooltips (`--island` / `--on-island`), `data-tooltip` / `Tooltip.set()` contract, runtime icon-only gate, disabled on mobile & touch screens. |
| `static/app.css` | App shell (`index.html`) | Locked `100dvh` `.shell`, `.topbar` & sliding `.mode-pill` on `--ground`, receding `.drawer` (`--tile-2`), chat list rows & hover/touch tools, phone slide-out drawer + `.scrim`, `.act-mark`/`.act-dot`, docked & floating `.notices`. |
| `static/chat.css` | Chat (`#view-chat`) & Code (`#view-code`) frame | Desktop single `--tile` (scrolling `.thread` + docked `.composer`) -> phone split tiles (`.thread` `--tile` + `.composer` `--raised` tile), `.empty` greeting, user `.bubble` (`--raised`), markdown, always-dark `--stage` code blocks, KaTeX/Mermaid, search galleries/videos, attachments, `.drop-hint`, `.lightbox`. |
| `static/settings.css` | Settings (`#view-settings`) | Single `--tile` with CSS container queries (`settings`): sticky `.set-head` (two-tone title), left `.set-nav` rail (sticky `.scroll-x` pill strip `< 44rem`), hairline-divided sections, profile editor, memories, Code projects/repos, notification switch grid. |
| `static/image.css` | Image (`#view-image`) + Chat image/tag tool steps | `.img-bar` tabs (`.segmented.on-ground`) on ground; Create 3-tile grid (`.img-controls` `--tile` \| `.stage` `--stage` \| `.queue` `--tile-2`); Gallery masonry/justified grid directly on `--ground`; LoRAs single `--tile`; `.img-lightbox` (black ground + photo + `--tile` `.lb-info`). |
| `static/code.css` | Code mode (`#view-code`, `#drawerCode`) | Extends `chat.css`: sticky `.code-session` bar, always-dark `--stage` `.code-run` commands & `.code-diff` unified diffs, `.code-card` approval card (`--raised`, `--signal` halo), `.code-banner`, `.code-loading` skeletons, repo-grouped drawer list, `.code-where-pill` / `.code-mode-pill`. |
| `static/connectors.css` | Connectors dialog, composer `/` menu, OAuth page | `.cx` fixed modal `--tile` over `--scrim` (popular apps `.cx-grid` catalog, details, tool policy, custom forms), `.slash-menu` `.pop` popover, `.approve` inline approval card, `.step-app` rows, `.oauth-done` layout. |
| `static/welcome.css` | First-visit onboarding (`<dialog class="welcome">`) | Centered `--tile` over `--scrim` on desktop; inset bottom-sheet tile on phones (`≤ 560px`), doorway mark, two-tone `.display` title, hairline `.welcome-list`. |
| `static/admin.css` | Admin dashboard (`admin.html`, `/admin`) | Sticky `.strip` + `.tabs.scroll-x` on `--ground`, 12-column `.bento` of `--tile` KPIs/tables/feeds & `--tile.stage` lead charts, `--series-1..5` palette, `.tooltip` (`--island`), `.ground-note` links on ground. |
| `static/setup.css` | First-run setup wizard (`setup.html`, `/setup`) | `.proto` bar & `.top` brand strip on `--ground`, 3-tile grid (`.steps` `--tile-2` \| `.pane` `--tile` \| `.side` `--tile-2`), `.step-nav` on `--ground`, memory-budget bar (`--seg-*`), and `data-step="done"` cobalt poster tile (`--accent`). |
| `static/oauth-done.html` | OAuth redirect landing page | Links `shiel.css` + `connectors.css`; single centered `--tile` (`.oauth-card`) on `--ground` with doorway mark, `.title`, status message, and `.btn-primary` return link. |

---

## 7. Motion, Accessibility & Banned Patterns

### Motion & Accessibility

- **Timing & easing:** `--ease: cubic-bezier(.16, 1, .3, 1)` with `--dur-1: 120ms`, `--dur-2: 200ms`, `--dur-3: 320ms`. State changes (hover, press, open/close, selection sliding) stay within `120–200ms`; drawers, toasts, and progress bars use `320ms`. No page-load choreography; at most one authored moment per surface.
- **Reduced motion:** `@media (prefers-reduced-motion: reduce)` in `shiel.css` collapses transitions/animations to `.01ms` / 1 iteration, removes `.live-text` gradient clipping (solid `var(--lt-rest)`), and stops `.door.live`. Mermaid scratch nodes (`[id^="dmmd"]`) enforce `transition: none !important` so layout measurements stay accurate.
- **Keyboard & focus:** Every interactive element must provide hover, `:focus-visible` (`2px solid var(--accent)`, `outline-offset: 2px`, `--r-sm`), active, and disabled states, plus loading, error, and empty states. `app.js` toggles `.by-pointer` on `pointerdown` and clears it on `Tab` or non-text keydown so pointer clicks never leave lingering rings. Controls on `--ground` or `--stage` use `--accent-on-ground` (or `--on-accent` on the cobalt `done` pane).
- **Touch & viewports:** Phone/coarse targets are `≥ 40px` (`2.5rem`–`2.75rem`). Every surface must work in light and dark themes across at least `1440×900`, `1024×768`, and `390×844` (phone, touch).
- **Copy voice:**
  - Direct, not cozy: no hospitality clichés, logo puns, or dictionary definitions outside the welcome modal.
  - Plain standard verbs over folksy substitutes: use *approve / review / import / create / returned / failed* rather than *say OK / come over / make / answered / didn't work*.
  - Don't anthropomorphize software (avoid *"wants to"*, *"needs you"*, *"knows"*, *"rests"*).
  - Use two-tone `.dim` headings only when the `.dim` part adds useful information (scope, count, repo, status); otherwise the title alone is enough.
  - Empty states explain the surface in one or two plain sentences; errors state what happened and what to do next; controls name their action. Omit trailing periods on headings and short labels. Use US English.

### Banned Patterns Checklist

- [ ] Hard-coded hex colors in surface stylesheets (only `#000`/`#fff` inside media overlays/lightboxes).
- [ ] Redefining `shiel.css` tokens or shared components in surface stylesheets, or using legacy token aliases (`--paper`, `--rule`, `--accent-ink`, `--code-bg`, `--sans`, `--serif`, `--warn`, `--radius-box`).
- [ ] Card-in-card nesting (boxes inside boxes instead of spacing + `--line` hairlines).
- [ ] Gradient text (except `.live-text` / `.step.live .step-label`) or `--dawn` on buttons, headings, or decorative backgrounds.
- [ ] Glassmorphism / backdrop blur as decoration.
- [ ] Colored accent stripes down the side of rounded boxes.
- [ ] Hard offset shadows (only `--shadow-raise` and `--shadow-pop` on raised/floating surfaces).
- [ ] Identical icon + heading + text card grids as page structure (except genuine directories like Connectors' catalog).
- [ ] Uppercase tracked micro-labels or kicker/eyebrow labels above headings.
- [ ] Monospace used as decoration, or emoji / Unicode glyphs used as UI icons.
- [ ] Decorative sparklines, progress rings, or in-content spinners (use `.skeleton` or `.door` / `.live-text`).
- [ ] Modals where inline UI would work.
- [ ] Using `font-feature-settings` for `ss01`–`ss20`, italicising Uncut Sans, applying `tabular-nums` to Uncut Sans, letting a CSS `font:` shorthand wipe out `font-variant-ligatures: none`, or letting `background:` wipe out `background-image: var(--chevron)`.
- [ ] Letter-spacing tighter than `-0.04em`.
- [ ] Theme-specific surface overrides that omit either `:root[data-theme="dark"]` or `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) }`.
- [ ] Tooltips (`data-tooltip` or `title`) on labeled buttons, full-sentence tooltips (> 3 words) or item-name tooltips, or using `title` instead of `data-tooltip` on icon-only buttons.

## Categorical Hue Wheel

A custom ordering for any chart or diagram that needs many distinguishable categories. It is meant to look pleasing and stay legible; it replaces the earlier continuous ramp, whose neighbouring steps were too close to tell apart.

- **Tokens (`static/shiel.css`):** `--wheel-l` (lightness), `--wheel-lift` (extra lightness on odd steps), `--wheel-c` (chroma, `.15`), `--wheel-h` (start hue, `255`). Light: `.58` / `.04`; dark: `.70` / `.08`.
- **Order:** hue advances 45° per step in `oklch`: 1 blue, 2 violet, 3 magenta, 4 coral, 5 amber, 6 lime, 7 green, 8 teal. Categories take steps in fill order, so neighbours are a full step apart.
- **Lightness alternates:** odd steps are lighter by `--wheel-lift`, so adjacent cells differ in both hue and lightness. Light-theme lightness is held to roughly 3:1 on `--tile` and on `--stage`.
- **Past eight:** a second lap reuses the hues, `.08` lighter and `.05` less saturated.
- **Side panel (`static/panel.css`, `static/panel-common.js`):** `.pc-step` reads `--i` (step 0–7), `--odd` and `--lap`, set per cell and legend swatch by `contextDiagram`; it applies the dark-mode alpha `--pc-w-a`. The Prompt / Cached / Completion token bar keeps `--pc-c1..3`.
- **Admin (`static/admin.css`):** `--series-1..5` take wheel steps 1, 2, 3, 5 and 8 (see above).
- **Rule:** never hard-code a chart hex. Add a step by extending the wheel, not by inventing a colour; check any new pairing for ≥ 3:1 against its surface.
