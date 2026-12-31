// Who signed in on a bill (design spec section 11, decision 0524): for each hearing that heard the
// bill and has a record, the organizations by position and mode, and the individuals as counts only
// (AGENTS.md rule 11, decision 0522). Nothing here reads or returns a person's name: core.testimony
// holds organizations, and core.testimony_counts holds numbers.
import type { Reader } from "@/lib/data/bills";
import { BLOCKED_TESTIMONY } from "@/lib/workspace-slots/server";
import { nameCase } from "@/lib/nameCase";

export type TestimonyPosition = "pro" | "con" | "other";
export type TestimonyMode = "testify" | "position_only" | "written";

/** One organization's sign-in on one hearing item: an org name from core.orgs, never a person's. */
export type OrgSignIn = {
  org: string;
  position: TestimonyPosition;
  mode: TestimonyMode;
  people: number;
};

/** Individuals on one hearing item, per position and mode: counts, never names. */
export type IndividualCount = {
  position: TestimonyPosition;
  mode: TestimonyMode;
  count: number;
};

export type HearingSignIns = {
  itemId: string;
  committeeName: string | null;
  chamberName: string | null;
  /** The hearing's day in the legislature's own zone (rule 7): "2025-03-03". */
  day: string;
  orgs: OrgSignIn[];
  individuals: IndividualCount[];
  /**
   * Each organization's id by its name, for a link to its lobbying page (K-939). Optional: an entry
   * cached before it has none, and the names then show as plain text.
   */
  orgIds?: Record<string, string>;
};

const POSITION_ORDER: Record<TestimonyPosition, number> = { pro: 0, con: 1, other: 2 };
const MODE_ORDER: Record<TestimonyMode, number> = { testify: 0, position_only: 1, written: 2 };

/** Support, then Oppose, then Other; within a position the most people first, then by name. */
export function sortSignIns(rows: readonly OrgSignIn[]): OrgSignIn[] {
  return [...rows].sort(
    (a, b) =>
      POSITION_ORDER[a.position] - POSITION_ORDER[b.position] ||
      b.people - a.people ||
      a.org.localeCompare(b.org) ||
      MODE_ORDER[a.mode] - MODE_ORDER[b.mode],
  );
}

/**
 * Every non-removed hearing with an item for this bill that has an organization or an individual
 * count, newest first. Three indexed reads by the bill (rule 25): the items through
 * hearing_items_bill, the organizations through testimony_bill, and the counts by their primary key.
 */
export async function signInsForBill(tx: Reader, billId: string): Promise<HearingSignIns[]> {
  const items = await tx.client.query<{ itemId: string; committeeName: string | null; chamberName: string | null; day: string }>(
    `select i.id as "itemId", c.name as "committeeName", ch.name as "chamberName",
            to_char(h.starts_at at time zone j.timezone, 'YYYY-MM-DD') as day
       from core.hearing_items i
       join core.hearings h on h.id = i.hearing_id and h.removed_at is null
       join core.jurisdictions j on j.id = h.jurisdiction_id
       left join core.committees c on c.id = h.committee_id
       left join core.chambers ch on ch.id = h.chamber_id
      where i.bill_id = $1
      order by h.starts_at desc, i.ordinal`,
    [billId],
  );
  if (items.rows.length === 0) return [];
  const ids = items.rows.map((r) => r.itemId);
  // An org a review merged into another (merged_into) shows under the one it was merged into.
  const orgs = await tx.client.query<{ itemId: string; org: string; orgId: string; position: TestimonyPosition; mode: TestimonyMode; people: number }>(
    `select t.hearing_item_id as "itemId", coalesce(m.id, o.id) as "orgId", coalesce(m.name, o.name) as org,
            t.position, t.mode, t.people_count as people
       from core.testimony t
       join core.orgs o on o.id = t.org_id
       left join core.orgs m on m.id = o.merged_into
      where t.bill_id = $1 and t.hearing_item_id = any($2::uuid[])`,
    [billId, ids],
  );
  const counts = await tx.client.query<{ itemId: string; position: TestimonyPosition; mode: TestimonyMode; count: number }>(
    `select hearing_item_id as "itemId", position, mode, individual_count as count
       from core.testimony_counts
      where hearing_item_id = any($1::uuid[]) and individual_count > 0`,
    [ids],
  );
  const byItem = new Map<string, Map<string, OrgSignIn>>();
  const idsByItem = new Map<string, Record<string, string>>();
  for (const stored of orgs.rows) {
    const r = { ...stored, org: nameCase(stored.org) };
    const ids = idsByItem.get(r.itemId) ?? {};
    ids[r.org] = r.orgId;
    idsByItem.set(r.itemId, ids);
    const rows = byItem.get(r.itemId) ?? new Map<string, OrgSignIn>();
    const key = `${r.orgId}/${r.position}/${r.mode}`;
    const had = rows.get(key);
    rows.set(key, { org: r.org, position: r.position, mode: r.mode, people: (had?.people ?? 0) + Number(r.people) });
    byItem.set(r.itemId, rows);
  }
  const countsByItem = new Map<string, IndividualCount[]>();
  for (const r of counts.rows) {
    const list = countsByItem.get(r.itemId) ?? [];
    list.push({ position: r.position, mode: r.mode, count: Number(r.count) });
    countsByItem.set(r.itemId, list);
  }
  return items.rows
    .map((i) => ({
      ...i,
      orgs: sortSignIns([...(byItem.get(i.itemId)?.values() ?? [])]),
      individuals: countsByItem.get(i.itemId) ?? [],
      orgIds: idsByItem.get(i.itemId) ?? {},
    }))
    .filter((i) => i.orgs.length > 0 || i.individuals.length > 0);
}

/**
 * The legislatures whose witness lists Kestrel reads, with the adapter's name in ingest.runs
 * (decision 0522; SOURCE in services/ingest/src/kestrel_ingest/adapters/tx_witness/parse.py, and
 * for Arizona in adapters/az_legservice/testimony.py, decision 0548).
 */
export const TESTIMONY_READ: Record<string, { adapter: string }> = {
  tx: { adapter: "tx-witness" },
  az: { adapter: "az-rts" },
};

// The lists below follow the testimony column of decision 0521's per-jurisdiction table
// (docs/decisions/0521-fiscal-note-links-from-ten-more-adapters.md, point 5). A legislature in none
// of them has a source queued for a later task (0521 point 6) and gets the "not loaded yet" line.

/** Legislatures that publish no record of who testified on a bill (0521: "no public source"). */
export const TESTIMONY_NONE: readonly string[] = [
  "al", "ar", "ga", "in", "ma", "ms", "mt", "ny", "nc", "sc", "wv", "pr", "nj", "la", "nm", "wy",
];

/**
 * Legislatures whose website restricts automated access to their testimony records (0521:
 * "blocked"): the sites in lib/blockedSites.ts marked for testimony. Florida, also "blocked" in
 * 0521, is so for what its records hold, not for site access, and has its own line.
 */
export const TESTIMONY_BLOCKED: readonly string[] = BLOCKED_TESTIMONY;

/** The newest finished read of the legislature's witness list adapter. Null when none. */
export async function testimonyRead(tx: Reader, abbr: string): Promise<{ adapter: string; asOf: Date } | null> {
  const adapter = TESTIMONY_READ[abbr.toLowerCase()]?.adapter;
  if (!adapter) return null;
  const { rows } = await tx.client.query<{ asOf: Date | null }>(
    `select max(finished_at) as "asOf" from ingest.runs where adapter = $1 and status = 'succeeded'`,
    [adapter],
  );
  const asOf = rows[0]?.asOf ?? null;
  return asOf ? { adapter, asOf } : null;
}

/** `testimonyRead` for the bill's own legislature. */
export async function testimonyReadForBill(tx: Reader, billId: string): Promise<{ adapter: string; asOf: Date } | null> {
  const { rows } = await tx.client.query<{ abbr: string }>(
    `select j.abbr from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id where b.id = $1`,
    [billId],
  );
  return rows[0] ? testimonyRead(tx, rows[0].abbr) : null;
}

/**
 * The empty panel's line: what the legislature publishes and what Kestrel has read. Copy by Neon,
 * used word for word. "No one has signed in" only once a run of the legislature's adapter has
 * succeeded (`read`); before that, "not loaded yet".
 */
export function testimonyEmpty(abbr: string, state: string, read: { asOf: Date | string } | null = null): string {
  const a = abbr.toLowerCase();
  if (a === "wa") {
    return "Kestrel has asked the Washington Legislature for its sign-in records and will show them, without individual names, when they arrive.";
  }
  if (TESTIMONY_READ[a]) {
    return read
      ? `No one has signed in on this bill at any ${state} hearing Kestrel has read.`
      : `Kestrel has not loaded testimony records from ${state} yet.`;
  }
  if (a === "fl") {
    return `${state} publishes testimony records only as scanned handwritten forms with home addresses and emails, so Kestrel does not read them.`;
  }
  if (TESTIMONY_NONE.includes(a)) return `${state} does not publish who testified on bills.`;
  if (TESTIMONY_BLOCKED.includes(a)) {
    return `${state}'s legislative website restricts automated access, so Kestrel cannot show its testimony records.`;
  }
  return `Kestrel has not loaded testimony records from ${state} yet.`;
}
