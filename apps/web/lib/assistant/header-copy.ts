// The few Ask Kestrel words that first-load pieces need (K-737, K-765): the header button, the
// first-open shell, the search dialog's extra row, and the bills page's button. They live apart
// from client/copy.ts so importing them never pulls the drawer's longer prose into a route's first
// load. Neon wrote the prose; it is applied verbatim.
export const ASK_HEADER_COPY = {
  title: "Ask Kestrel",
  close: "Close",
  close_label: "Close Ask Kestrel",
  /** The search dialog's extra row and the bills page's button (K-765). */
  ask_row: "Ask Kestrel: {text}",
  ask_about: "Ask Kestrel about this",
  /** The minimized bar at 768 px and below (K-1027). */
  reopen: "Open Ask Kestrel",
} as const;

/** "{model}" and the like filled in. */
export function fill(text: string, values: Record<string, string | number>): string {
  return text.replace(/\{(\w+)\}/g, (whole, key: string) => (key in values ? String(values[key]) : whole));
}
