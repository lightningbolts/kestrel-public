// Reader-facing words of the bill page's lobbying, sign-in and rules panel under the connections map
// (components/BillConnectionsLobbyRules.tsx, K-1029), as approved. Listed in the K-1029 copy file.

export const LOBBY_RULES_COPY = {
  lobbiedTitle: "Organizations that lobbied on it",
  signedTitle: "Organizations that signed in",
  rulesTitle: "Rules from this bill",
  /** Where the place's reports state no position (SOURCE_STATES_POSITIONS). */
  noPosition: "Lobbying reports list the bill, not support or oppose positions.",
  /** Where a row shows a position a report states (K-978). */
  statedPosition: "Positions come directly from the lobbying reports.",
  /** Where the place's reports can state one and no row shown has one (K-1110). */
  noneStated: "No position is stated for the organizations shown.",
  /** Sign-ins count people; individuals are never named (rule 11). */
  signedPeople: "People who signed in for each organization, by position.",
  explorer: "Open in the connections explorer",
} as const;

/** The line under the bill panel's lobbying table. */
export const lobbiedLine = (shown: boolean, placeStates: boolean): string =>
  shown ? LOBBY_RULES_COPY.statedPosition : placeStates ? LOBBY_RULES_COPY.noneStated : LOBBY_RULES_COPY.noPosition;

/** The explorer legend's sentence about lobbying lines, or null with none drawn. True for a mixture of places. */
export function lobbyLineNote(edges: readonly { kind: string; stated?: string; placeStates?: boolean }[]): string | null {
  const lines = edges.filter((e) => e.kind === "lobbied");
  if (lines.length === 0) return null;
  if (lines.some((e) => e.stated)) {
    return "A lobbying line is navy for support alone, amber for opposition alone. Other lines may have multiple positions or neither.";
  }
  return lines.some((e) => e.placeStates) ? "No lobbying line here has a stated position." : "A lobbying report names a bill; it does not say support or oppose.";
}

/** "5 of 45": rows shown of the exact total. */
export const shownOf = (shown: number, total: number): string => `${shown.toLocaleString("en-US")} of ${total.toLocaleString("en-US")}`;

export type AllIn = "lobbying" | "signed" | "rules" | "explorer";
const PLACE: Record<AllIn, string> = { lobbying: "Lobbying", signed: "Who signed in", rules: "Rules", explorer: "the connections explorer" };

/**
 * The link to every row. The number only where the total is exact without an unbounded count (a
 * stored count, or a group whose every row was read); else no number.
 */
export const allIn = (total: number | null, where: AllIn): string =>
  total === null ? `See all in ${PLACE[where]}` : `See all ${total.toLocaleString("en-US")} in ${PLACE[where]}`;
