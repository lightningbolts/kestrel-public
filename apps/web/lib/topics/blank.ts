// What a state with no answer says instead (K-1185), on the page, in the assistant and on its charts.
// None of these ever means the state has no rule. Its own file, so a chart in the browser loads no readings.
export const BLANK = {
  unread: "Not read yet",
  /** Kestrel does not yet hold this state's code (K-1230). */
  unloaded: "Code not loaded",
  searched: "No answer found",
  nothing: "No matching law found",
  none: "No answer in the law read",
  unsettled: "Unconfirmed",
  /** Rules were found, and none is both general and in force today (K-1221). */
  narrow: "No general rule found",
  doubtful: "Not confirmed that it covers all",
  dated: "No rule in force found",
} as const;
export type Blank = keyof typeof BLANK;
