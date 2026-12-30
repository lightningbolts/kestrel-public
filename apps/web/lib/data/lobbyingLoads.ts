// The lobbying pages' shared reads (K-939, decision 0840). Each page waits on one cache entry: the
// rollups change at most once an hour, so an entry is the same for every reader. A miss (a junk
// address) is never stored (decision 0471). perRequest lets the tab title and the page share the
// one lookup.
import { publicConnection, sharedRead } from "@/lib/cache";
import { perRequest } from "@/lib/requestCache";
import { filingCalendar } from "@/lib/data/lobbyingLabels";
import { localDay } from "@/lib/data/rulesKinds";
import {
  readBillLobbying,
  readFiler,
  readOrg,
  readOverview,
  readSpendersCsv,
  type LobbyFilters,
} from "@/lib/data/lobbyingPublic";

/**
 * Each entry is several statements, and the rollup commits batch by batch: in one snapshot no page
 * holds a total from before a commit beside rows from after it (K-978, decision 0875).
 */
const WHOLE = { pipeline: true, snapshot: true } as const;

/** Raise a key's number when the shape of what it holds changes. */
const OVERVIEW = "lobby-overview-5";
const ORG = "lobby-org-3";
const FILER = "lobby-filer-3";
const BILL = "lobby-bill-5";
const CSV = "lobby-csv-5";

const filterKey = (f: LobbyFilters) => [f.place, f.period, f.q, f.issue, f.page > 1 ? f.page : null] as const;

export const loadLobbyOverview = perRequest((json: string) => {
  const f = JSON.parse(json) as LobbyFilters;
  // The place's local day is in the key: which period is complete changes at its midnight.
  const today = localDay(filingCalendar(f.place).zone);
  // A place with no totals yet is answered but never stored, so "No totals" does not outlive its
  // first load (K-1005).
  return sharedRead([OVERVIEW, ...filterKey(f), today], (client) => readOverview(client, f, today), {
    ...WHOLE,
    keep: (data) => data.period !== null,
  });
});

export const loadLobbyOrg = perRequest((id: string) => sharedRead([ORG, id], (client) => readOrg(client, id), WHOLE));

export const loadLobbyFiler = perRequest((key: string) => sharedRead([FILER, key], (client) => readFiler(client, key), WHOLE));

/**
 * One page of a bill's organizations; each page is its own entry. A page past the end is answered
 * from the last page's entry, so a made-up number never adds one: page 1's entry says how many. It
 * also says which version of the list it is from, and the other pages are kept under that version,
 * so a new page 1 is never followed by an older list's pages. When the rollup writes between the
 * two reads, the later page carries the newer version, and its reader can tell.
 */
export async function loadBillLobbying(billId: string, page = 1) {
  // A bill whose legislature has no lobbying that names bills is answered but never stored, so the
  // answer does not outlive that state's first load (K-978).
  let none: Awaited<ReturnType<typeof readBillLobbying>> = null;
  const load = async (n: number, version?: string) =>
    (await sharedRead(
      [BILL, billId, n, version],
      async (client) => {
        const data = await readBillLobbying(client, billId, n);
        if (!data || data.place) return data;
        none = data;
        return null;
      },
      WHOLE,
    )) ?? none;
  const first = await load(1);
  if (!first || page <= 1) return first;
  const last = Math.max(1, Math.ceil(first.total / first.size));
  return last === 1 ? first : load(Math.min(page, last), first.version);
}

/**
 * The same page read now and kept nowhere, for a reader who came from an alert: the filing it names
 * may be newer than the shared entry (K-1041). Dropping the entry instead would write it again on
 * the next view.
 */
export async function freshBillLobbying(billId: string, page = 1) {
  const on = publicConnection(WHOLE);
  try {
    return await on.use((client) => readBillLobbying(client, billId, page));
  } finally {
    await on.close();
  }
}

export function loadSpendersCsv(f: LobbyFilters) {
  // A choice with no list (a junk place or period) is a miss: it is never stored (decision 0471).
  // The place's local day is in the key, as the overview's is: the period it opens on moves with it.
  const today = localDay(filingCalendar(f.place).zone);
  return sharedRead([CSV, f.place, f.period, f.q, f.issue, today], async (client) => {
    const list = await readSpendersCsv(client, f, today);
    return list.period ? list : null;
  }, WHOLE);
}
