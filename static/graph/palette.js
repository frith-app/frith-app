/**
 * Folder color palette for the Shiel graph views.
 *
 * Provenance: the four folder hues below are a subset of the validated default
 * categorical palette from the `dataviz` skill (references/palette.md), chosen
 * by an exhaustive all-subset search (tools/search-palette-subsets.mjs):
 *
 *   - A force graph is a spatially scattered mark form, so the ALL-PAIRS CVD
 *     gate applies (any two folders can sit next to each other on screen).
 *   - No 4-subset of the documented 8 hues clears the strict all-pairs gate
 *     (CVD Delta E >= 8 in both modes); the documented cap for strict passes
 *     is 3 slots. Two 4-subsets clear the hard normal-vision floor (>= 15)
 *     with CVD in the 6-8 warn band in dark mode only.
 *   - [blue, yellow, magenta, green] (documented slots 1, 4, 5, 6 - relative
 *     order preserved, no re-stepping) is the chosen set:
 *       worst all-pairs CVD  Delta E 13.0 light / 6.9 dark (OKLab x100)
 *       worst all-pairs normal-vision Delta E 19.6 light / 19.3 dark
 *
 * The 6-8 dark-mode CVD warn band is legal ONLY with secondary encoding, which
 * this component ships by construction:
 *   - a persistent folder legend (never color-alone identity),
 *   - direct node labels (hover + auto/all modes),
 *   - a table/list view in the universal (settings) graph,
 *   - hover tooltips naming the folder explicitly.
 *
 * Folders beyond the 4-slot capacity fold into a neutral "Other" treatment
 * (muted gray + legend entry) - identity there is carried by labels, never by
 * color alone. Re-run the skill's validator if Shiel swaps in brand colors:
 *   node <dataviz>/scripts/validate_palette.js "<hex,hex,...>" --mode light --pairs all
 *   node <dataviz>/scripts/validate_palette.js "<hex,hex,...>" --mode dark  --pairs all
 */

/** Fixed slot order - hues are assigned in this order, never cycled. */
export const FOLDER_SLOTS = [
  { slot: 0, hue: "blue",    light: "#2a78d6", dark: "#3987e5" },
  { slot: 1, hue: "yellow",  light: "#eda100", dark: "#c98500" },
  { slot: 2, hue: "magenta", light: "#e87ba4", dark: "#d55181" },
  { slot: 3, hue: "green",   light: "#008300", dark: "#008300" },
];

/** Maximum distinct folder colors (validated all-pairs capacity, see header). */
export const FOLDER_COLOR_CAPACITY = FOLDER_SLOTS.length;

/** Neutral treatment for folders beyond capacity. */
export const OTHER_COLOR = { light: "#7c7b74", dark: "#94938a" };

/**
 * Chart chrome + ink tokens (dataviz palette.md "Chart chrome & ink" and
 * surfaces). The graph component applies these as inline CSS custom properties
 * on its container so the surrounding chrome (headers, chips, tooltips) and the
 * canvas renderer read one source of truth.
 */
export const CHROME = {
  light: {
    surface:    "#fcfcfb", // chart surface
    plane:      "#f9f9f7", // page plane
    ink:        "#0b0b0b", // primary text
    inkSecondary: "#52514e",
    inkMuted:   "#898781", // axis/labels
    gridline:   "#e1e0d9",
    baseline:   "#c3c2b7",
    border:     "rgba(11,11,11,0.10)",
    edgeNeutral:"#898781",
    halo:       "#fcfcfb", // text halo over marks
  },
  dark: {
    surface:    "#1a1a19",
    plane:      "#0d0d0d",
    ink:        "#f0efec",
    inkSecondary: "#c3c2b7",
    inkMuted:   "#898781",
    gridline:   "#2c2c2a",
    baseline:   "#383835",
    border:     "rgba(255,255,255,0.10)",
    edgeNeutral:"#898781",
    halo:       "#1a1a19",
  },
};

/**
 * Assigns folders to validated color slots.
 *
 * Assignment is FIRST-SEEN and sticky: the first folder discovered gets slot 0
 * (blue), the next slot 1 (yellow), and so on - the fixed slot order is never
 * cycled and existing folders never change color when the folder set changes
 * ("color follows the entity, never its rank"). Folders beyond capacity fold
 * into `other` (slot -1).
 *
 * NOTE for the Shiel integration: persist the folder->slot mapping (e.g. in
 * profile settings) across sessions so colors stay stable over time; an
 * in-memory palette re-derives assignment from discovery order each run.
 */
export function createFolderPalette(options = {}) {
  const capacity = options.capacity ?? FOLDER_COLOR_CAPACITY;
  const assignment = new Map(); // folder name -> slot index (0..capacity-1) or -1 (other)
  let otherCount = 0;

  function slotOf(folder) {
    if (assignment.has(folder)) return assignment.get(folder);
    let slot;
    if (assignment.size < capacity && ![...assignment.values()].includes(-1)) {
      slot = [...assignment.values()].filter((s) => s >= 0).length;
    } else {
      slot = -1;
      otherCount++;
    }
    assignment.set(folder, slot);
    return slot;
  }

  return {
    capacity,
    /** Slot index for a folder (assigns on first sight; -1 = folded into Other). */
    slotOf,
    /** Hex for a folder in a mode ("light" | "dark"). */
    colorFor(folder, mode = "light") {
      const slot = slotOf(folder);
      if (slot < 0) return OTHER_COLOR[mode];
      return FOLDER_SLOTS[slot][mode];
    },
    /** All folders seen so far, in assignment order. */
    folders() {
      return [...assignment.entries()]
        .filter(([, s]) => s >= 0)
        .sort((a, b) => a[1] - b[1])
        .map(([f]) => f);
    },
    /** Folders folded into the neutral "Other" treatment. */
    otherFolders() {
      return [...assignment.entries()].filter(([, s]) => s < 0).map(([f]) => f);
    },
    /** Legend model: [{folder, color(light/dark), isOther}] in slot order. */
    legend(mode = "light") {
      const items = [...assignment.entries()]
        .filter(([, s]) => s >= 0)
        .sort((a, b) => a[1] - b[1])
        .map(([folder, slot]) => ({ folder, color: FOLDER_SLOTS[slot][mode], isOther: false }));
      const others = [...assignment.entries()].filter(([, s]) => s < 0);
      if (others.length) {
        items.push({
          folder: others.length === 1 ? others[0][0] : `Other (${others.length} folders)`,
          color: OTHER_COLOR[mode],
          isOther: others.length > 1,
          folders: others.map(([f]) => f),
        });
      }
      return items;
    },
    /** Forget all assignments (tests / theme resets). */
    reset() {
      assignment.clear();
      otherCount = 0;
    },
  };
}