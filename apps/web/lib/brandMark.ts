/** The Kestrel mark's two shapes, the notched upright and the wing with its leg, the two feather cuts
    drawn wide enough to stay clear at header size (K-1170, decision 0955). */
export const BRAND_MARK_PATHS = [
  "M4 10H36.5L29.5 52L36.5 90H4Z",
  "M34.50 52.00C40.00 25.00 62.00 10.00 98.00 10.00C97.59 14.31 96.76 18.37 95.55 22.14C82.35 23.39 70.38 27.53 59.50 34.75L62.50 39.25C72.07 32.84 82.03 29.15 93.39 27.78C92.04 30.76 90.44 33.51 88.61 36.01C77.67 36.74 67.16 39.35 56.88 44.05L59.12 48.95C67.20 45.24 75.13 42.96 83.44 41.90C79.00 46.11 73.76 49.20 68.00 51.00L98 90H65.5Z",
] as const;

/** The mark as markup, for a page answered as plain HTML outside the Next.js layout. */
export const BRAND_MARK_SVG =
  '<svg class="brand-mark" viewBox="4 10 94 80" width="26" height="22" fill="currentColor" aria-hidden="true" focusable="false">' +
  BRAND_MARK_PATHS.map((d) => `<path d="${d}"/>`).join("") +
  "</svg>";

/** The mark's size and place beside the 20 px word, the same as .brand-mark in globals.css. */
export const BRAND_MARK_CSS = ".brand-mark{width:26px;height:22px;margin-right:8px;vertical-align:-4.5px;color:var(--navy)}";
