// The as-of time a page passes to its Ask AI mount (K-727). It is the newest of the source as-of
// values the page already read and shows, so the panel can say when an answer's facts are older
// than the page. It reads nothing itself.
/** The as-of a person's panel gets: the profile's own time, which the builder also reads (K-727). */
export function personPanelAsOf(m: { asOf: Date | string | null | undefined }): string | null {
  return newestAsOf(m.asOf);
}

/** The as-of a committee's panel gets: the committee's own time and the hearings in the builder's windows. */
export function committeePanelAsOf(
  c: { asOf: Date | string | null | undefined },
  hearings: readonly { asOf: Date | string | null | undefined }[],
  recent: readonly { asOf: Date | string | null | undefined }[],
): string | null {
  return newestAsOf(c.asOf, ...hearings.map((h) => h.asOf), ...recent.map((h) => h.asOf));
}

export function newestAsOf(...values: (Date | string | null | undefined)[]): string | null {
  let best: number | null = null;
  let out: string | null = null;
  for (const value of values) {
    if (value === null || value === undefined || value === "") continue;
    const date = value instanceof Date ? value : new Date(value);
    const time = date.getTime();
    if (Number.isNaN(time)) continue;
    if (best === null || time > best) {
      best = time;
      out = date.toISOString();
    }
  }
  return out;
}
