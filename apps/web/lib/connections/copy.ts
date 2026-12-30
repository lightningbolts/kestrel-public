// The sentences the connections explorer prints about votes and its record pickers (K-1031).

export const CONNECTIONS_COPY = {
  /** `where` is " in the House", or empty for a legislature of one chamber; `on` lists the votes. */
  nobodyBroke: (where: string, on: string) => `Nobody broke with their party${where} on ${on}.`,
  brokeOnMany: (n: number) => `Broke with their party on ${n} votes`,
  /** `of` is " (HB 2)" for a bill opened beside the map's center, or empty. */
  moreBreakers: (n: number, of = "") =>
    n === 1 ? `1 more legislator broke with their party${of}. They are listed in the table.` : `${n} more legislators broke with their party${of}. All are listed in the table.`,
  /** `who` is "Democrats", or "Democrats and Republicans". */
  splitEvenly: (who: string, on: string) => `The ${who} split evenly on ${on}, so no one broke with the party.`,
  leftOut: (rest: string) => `Not on the map: ${rest}.`,
  everyVote: "See every vote on this bill",
} as const;

/** The record pickers. */
export const PICKER_COPY = {
  hint: "Type a bill number (HR 195, US HR 195), a legislator, a committee, a statute cite, an organization, a lobbyist, a rule, or an agency.",
  searching: "Searching.",
  none: (q: string) => `No matches for “${q}”`,
  failed: "Search failed. Try again.",
  fromMap: "From the current map",
  recent: "Recent",
  /** `field` is the picker's own label. */
  clear: (field: string) => `Clear ${field}`,
  count: (n: number) => `${n} ${n === 1 ? "result" : "results"}. Use up and down arrows to move, and Enter to choose.`,
} as const;
