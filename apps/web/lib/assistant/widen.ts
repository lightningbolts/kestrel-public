// K-805: small models add filters the question never gave. Live on 2026-12-12, "Who is Chris Corry?"
// on the on-device model searched people with state "pa"; he serves in Washington, so the search
// found nobody and the model answered that he does not exist. A name or bill search that finds
// nothing under a state or chamber filter runs once more without them, and the result says so.

// K-818: a lobbying search on one bill with a client the model made up ("Washington PDC") found
// no filings; the bill's filings are what the question wants, so its other filters are widened too.
const WIDEN: Record<string, { list: string; filters: readonly string[]; needs?: string }> = {
  search_people: { list: "people", filters: ["state", "chamber"] },
  search_bills: { list: "bills", filters: ["state", "chamber"] },
  find_lobbying: { list: "filings", filters: ["client", "filer", "issue", "period_from", "period_to"], needs: "bill_id" },
  // "What has the Finance committee heard recently?" came with dates in 2024, and the read was empty.
  get_hearings: { list: "hearings", filters: ["from", "to"], needs: "committee_id" },
  // K-820: "What bills has Chris Corry sponsored?" found his id but kept states "pa", and no bills.
  find_bills: { list: "bills", filters: ["states", "state", "chamber"], needs: "sponsor" },
};

type Run = (args: Record<string, unknown>) => Promise<unknown>;

/** The number of a query that is only a bill identifier ("HB 99999", "S.B. 12"), else null. */
export function billNumber(text: string): string | null {
  const m = /^\s*[A-Za-z][A-Za-z.\s]{0,12}?\s*0*(\d{1,6})\s*$/.exec(text);
  return m ? m[1]! : null;
}

/** Run a search; when its filters leave it empty, run it again without them. */
export async function widenEmptySearch(tool: string, args: Record<string, unknown>, run: Run): Promise<unknown> {
  const value = await run(args);
  const rule = WIDEN[tool];
  if (!rule || (rule.needs && !args[rule.needs])) return value;
  const list = rule.list;
  const filters = rule.filters.filter((k) => args[k] !== undefined && args[k] !== null && args[k] !== "");
  const rows = (value as Record<string, unknown> | null)?.[list];
  if (!filters.length || !Array.isArray(rows) || rows.length) return value;
  const wider = { ...args };
  for (const k of filters) delete wider[k];
  const again = await run(wider);
  let more = (again as Record<string, unknown> | null)?.[list];
  // K-832: "Tell me about HB 99999 in Washington" widened to every legislature and found New
  // York's R 1, which the model then described. A search for a bill number keeps only bills that
  // carry that number; with none, the empty result stands.
  const asked = tool === "search_bills" && typeof args.query === "string" ? billNumber(args.query) : null;
  if (asked && Array.isArray(more)) {
    more = more.filter((b) => billNumber(String((b as Record<string, unknown>)?.identifier ?? "")) === asked);
    if (Array.isArray(more) && more.length) (again as Record<string, unknown>)[list] = more;
  }
  if (!Array.isArray(more) || !more.length) return value;
  const named = filters.map((k) => `${k}=${JSON.stringify(args[k])}`).join(", ");
  return {
    ...(again as Record<string, unknown>),
    widened: tool === "find_lobbying"
      ? `Nothing matched with ${named}, so these are every filing on the bill.`
      : tool === "get_hearings"
      ? `Nothing matched with ${named}, so these are the committee's hearings at any date.`
      : `Nothing matched with ${named}, so these results are from every ${filters.length === 1 && filters[0] === "chamber" ? "chamber" : "legislature"}. Check each result's state before you answer.`,
  };
}

/** Two to four capitalized words, as a legislator's name is written ("Chris Corry", "Mary Lou Dye"). */
const PERSON_NAME = /^[A-Z][a-z'’.-]+(?:\s+[A-Z][A-Za-z'’.-]*){1,3}$/;

function emptyBills(value: unknown): boolean {
  const bills = (value as { bills?: unknown } | null)?.bills;
  return Array.isArray(bills) && bills.length === 0;
}

/**
 * K-832: "What bills has Chris Corry sponsored this session?" searched bill text for "Chris Corry"
 * and found nothing. An empty find_bills whose query is a name that resolves to exactly one
 * legislator runs once more as that legislator's sponsored bills, and the result says so.
 */
export async function sponsorFallback(
  args: Record<string, unknown>,
  value: unknown,
  resolveSponsor: (name: string) => Promise<string | null>,
  run: Run,
): Promise<{ value: unknown; args: Record<string, unknown> } | null> {
  const query = typeof args.query === "string" ? args.query.trim() : "";
  if (args.sponsor || !PERSON_NAME.test(query) || !emptyBills(value)) return null;
  const sponsor = await resolveSponsor(query);
  if (!sponsor) return null;
  // Only the page size is kept: the filters a small model adds to a name search (states ["us"],
  // introduced dates in 2024, a type) were what emptied it, and the person's current bills are
  // what the question wants (K-834).
  const rest = typeof args.limit === "number" ? { limit: args.limit } : {};
  const next = { ...rest, sponsor };
  const again = await run(next);
  if (emptyBills(again) || !again || typeof again !== "object") return null;
  return { value: { ...(again as Record<string, unknown>), widened: `No bill text matched ${JSON.stringify(query)}, so these are the bills that person sponsors.` }, args: next };
}
