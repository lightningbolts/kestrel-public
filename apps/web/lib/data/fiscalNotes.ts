// Fiscal notes on a bill (spec section 18, design spec section 11, decision 0112). OFM publishes a
// package per version costed (and per amendment or proposed substitute): Partial, then Final, then
// Revised, each a new package. The panel shows the newest package of each, with its agency notes.
// A note or package that did not parse is shown as "Not parsed" with its link, never as zero.
// Since K-224 (decision 0301) Texas, Utah, Wyoming, and Maine notes are packages too, one note
// each, with status "published"; a note that prints no date shows the day it was first seen.
import type { Reader } from "@/lib/data/bills";
import { BLOCKED_FISCAL } from "@/lib/workspace-slots/server";

export type FiscalAmounts = Record<string, Record<string, number>>;

export type FiscalNote = {
  id: string;
  agency: string;
  form: "state" | "judicial" | "revenue" | "local" | null;
  impact: "none" | "indeterminate" | "estimated" | null;
  fte: number | null;
  localImpact: boolean | null;
  amounts: FiscalAmounts;
  sourceUrl: string;
  parsed: boolean;
};

export type FiscalPackage = {
  packageId: number;
  status: "partial" | "final" | "revised" | "published";
  versionId: string | null;
  /** The version's label ("ESHB"), or OFM's version key ("1878-S.E") when no version is stored. */
  versionLabel: string;
  proposed: boolean;
  amendment: string | null;
  /** Null when the note prints no date (Wyoming, Maine): `firstSeen` stands in. */
  publishedOn: string | null;
  firstSeen: string;
  /** The office it comes from: "wa-ofm", "tx-lbb", "ut-lfa", "wy-lso", "me-ofpr". */
  source: string;
  sourceUrl: string;
  parseStatus: "pending" | "parsed" | "needs_review" | "failed" | "link_only";
  adapter: string | null;
  asOf: Date | null;
  notes: FiscalNote[];
};

/**
 * The newest package for each thing costed (a version, an amendment, a proposed substitute), newest
 * first, with its notes in page order. A package that left OFM's list is not shown.
 */
export async function fiscalNotesForBill(tx: Reader, billId: string): Promise<FiscalPackage[]> {
  const { rows } = await tx.client.query<Omit<FiscalPackage, "notes">>(
    `select p.package_id as "packageId", p.status, p.version_id as "versionId",
            coalesce(v.version_label, p.version_key) as "versionLabel", p.proposed, p.amendment,
            p.published_on::text as "publishedOn", p.first_seen_at::date::text as "firstSeen", p.source,
            p.source_url as "sourceUrl", p.parse_status as "parseStatus",
            r.adapter,
            (select max(x.finished_at) from ingest.runs x where x.adapter = r.adapter and x.status = 'succeeded') as "asOf"
       from (select distinct on (version_key, proposed, coalesce(amendment, '')) *
               from core.fiscal_note_packages
              where bill_id = $1 and removed_at is null
              order by version_key, proposed, coalesce(amendment, ''), published_on desc nulls last, package_id desc) p
       left join core.bill_versions v on v.id = p.version_id
       left join ingest.runs r on r.id = p.last_run_id
      order by coalesce(p.published_on, p.first_seen_at::date) desc, p.package_id desc`,
    [billId],
  );
  if (rows.length === 0) return [];
  const notes = await tx.client.query<FiscalNote & { packageId: number; fte: string | null; parseStatus: string }>(
    `select n.id, n.package_id as "packageId", n.agency, n.form, n.impact, n.fte, n.local_impact as "localImpact",
            n.amounts, n.source_url as "sourceUrl", n.parse_status as "parseStatus"
       from core.fiscal_notes n
      where n.package_id = any($1::int[])
      order by n.package_id, n.page nulls last, n.agency`,
    [rows.map((r) => r.packageId)],
  );
  const byPackage = new Map<number, FiscalNote[]>();
  for (const { packageId, parseStatus, fte, ...n } of notes.rows) {
    const list = byPackage.get(packageId) ?? [];
    list.push({ ...n, fte: fte === null ? null : Number(fte), parsed: parseStatus === "parsed", amounts: n.amounts ?? {} });
    byPackage.set(packageId, list);
  }
  return rows.map((p) => ({ ...p, notes: byPackage.get(p.packageId) ?? [] }));
}

/** The bienniums a note's table has, in order, and its accounts in the order first printed. */
export function fiscalTable(amounts: FiscalAmounts): {
  bienniums: string[];
  accounts: string[];
  cell: (account: string, biennium: string) => number;
  total: (biennium: string) => number;
} {
  const bienniums = Object.keys(amounts).sort();
  const accounts: string[] = [];
  for (const b of bienniums) for (const a of Object.keys(amounts[b] ?? {})) if (!accounts.includes(a)) accounts.push(a);
  const cell = (a: string, b: string) => amounts[b]?.[a] ?? 0;
  const total = (b: string) => accounts.reduce((s, a) => s + cell(a, b), 0);
  return { bienniums, accounts, cell, total };
}

/** Whole dollars as printed, with a minus sign for savings: "$251,141", "−$93,741,000". */
export function formatDollars(n: number): string {
  const s = `$${Math.abs(Math.round(n)).toLocaleString("en-US")}`;
  return n < 0 ? `−${s}` : s;
}

/**
 * The newest finished read of the legislature's fiscal note adapter, which an empty panel cites
 * (AGENTS.md section 8). Null for a legislature whose notes Kestrel does not read.
 */
export async function fiscalRead(tx: Reader, abbr = "wa"): Promise<{ adapter: string; asOf: Date } | null> {
  const adapter = FISCAL_READ[abbr.toLowerCase()]?.adapter;
  if (!adapter) return null;
  const { rows } = await tx.client.query<{ asOf: Date | null }>(
    `select max(finished_at) as "asOf" from ingest.runs where adapter = $1 and status = 'succeeded'`,
    [adapter],
  );
  const asOf = rows[0]?.asOf ?? null;
  return asOf ? { adapter, asOf } : null;
}

/** `fiscalRead` for the bill's own legislature. */
export async function fiscalReadForBill(tx: Reader, billId: string): Promise<{ adapter: string; asOf: Date } | null> {
  const { rows } = await tx.client.query<{ abbr: string }>(
    `select j.abbr from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id where b.id = $1`,
    [billId],
  );
  return rows[0] ? fiscalRead(tx, rows[0].abbr) : null;
}

/** The OFM adapter's name in ingest.runs (services/ingest/src/kestrel_ingest/fiscal/listing.py). */
export const FISCAL_ADAPTER = "wa-ofm-fiscal-notes";

/**
 * The legislatures whose notes Kestrel reads, with the office and its adapter
 * (services/ingest/src/kestrel_ingest/fiscal/states_live.py, decision 0301).
 */
export const FISCAL_READ: Record<string, { office: string; adapter: string }> = {
  wa: { office: "Office of Financial Management (OFM)", adapter: FISCAL_ADAPTER },
  tx: { office: "Legislative Budget Board (LBB)", adapter: "tx-lbb-fiscal-notes" },
  ut: { office: "Office of the Legislative Fiscal Analyst", adapter: "ut-lfa-fiscal-notes" },
  wy: { office: "Legislative Service Office (LSO)", adapter: "wy-lso-fiscal-notes" },
  me: { office: "Office of Fiscal and Program Review", adapter: "me-ofpr-fiscal-notes" },
  // Links only, from the bill pages and database the state adapters read (decision 0517, K-464).
  md: { office: "Department of Legislative Services (DLS)", adapter: "md-mgaleg" },
  nj: { office: "Office of Legislative Services (OLS)", adapter: "nj-njleg-bills" },
  // Links only, from the payloads ten more state adapters read (decision 0521, K-468).
  pa: { office: "General Assembly", adapter: "pa-palegis" },
  ia: { office: "Legislative Services Agency (LSA)", adapter: "ia-legis" },
  la: { office: "Legislative Fiscal Office (LFO)", adapter: "la-legis" },
  ne: { office: "Legislative Fiscal Office", adapter: "ne-legislature" },
  ky: { office: "Legislative Research Commission (LRC)", adapter: "ky-lrc" },
  ks: { office: "Division of the Budget", adapter: "ks-kslegislature" },
  de: { office: "Office of the Controller General", adapter: "de-legis" },
  id: { office: "Legislature", adapter: "id-legislature" },
  nm: { office: "Legislative Finance Committee (LFC)", adapter: "nm-nmlegis" },
  mo: { office: "Oversight Division", adapter: "mo-legislature" },
  // Links only, from the pages four more state adapters read (decision 0530, K-478).
  ct: { office: "Office of Fiscal Analysis (OFA)", adapter: "ct-cga" },
  il: { office: "General Assembly", adapter: "il-ilga" },
  mi: { office: "Legislature", adapter: "mi-legislature" },
  oh: { office: "Legislative Service Commission (LSC)", adapter: "oh-solar" },
  // Links only (decision 0529, K-477): NC, VA and WI from the payloads their adapters read; SC from
  // each bill's fiscal impact statement listing, read by its own runner.
  nc: { office: "Fiscal Research Division", adapter: "nc-ncleg" },
  sc: { office: "Revenue and Fiscal Affairs Office", adapter: "sc-rfa-fiscal-notes" },
  va: { office: "Department of Planning and Budget", adapter: "va-lis" },
  wi: { office: "Legislative Reference Bureau", adapter: "wi-legis" },
  // Links only: Kestrel never reads cbo.gov (decision 0301, K-223).
  us: { office: "Congressional Budget Office (CBO)", adapter: "us-cbo-links" },
};

/** Legislatures that publish no fiscal notes (decision 0301, tier C). */
export const FISCAL_NONE: readonly string[] = ["dc", "hi", "ma", "ms", "ny", "ri", "wv"];
/**
 * Legislatures whose notes their site's robots.txt forbids reading (rule 12, decision 0301), from
 * the one list of sites Kestrel does not fetch (lib/blockedSites.ts, decision 0392).
 */
export const FISCAL_BLOCKED: readonly string[] = BLOCKED_FISCAL;

/**
 * The empty panel's line for a bill with no fiscal note: what its legislature publishes. Copy by
 * Neon. A legislature whose office Kestrel reads gets "has not published" only once a run of its
 * fiscal adapter has succeeded (`read`, from fiscalRead); before that the panel says Kestrel has
 * not loaded the office's notes yet, never that the office published none (decision 0392).
 */
export function fiscalEmpty(abbr: string, state: string, read: { asOf: Date | string } | null = null): string {
  const a = abbr.toLowerCase();
  const office = FISCAL_READ[a];
  if (a === "us") {
    return read
      ? "The Congressional Budget Office has not published a cost estimate for this bill."
      : "Kestrel has not loaded cost estimates from the Congressional Budget Office yet.";
  }
  if (office) {
    return read
      ? `${state}'s ${office.office} has not published a fiscal note for this bill.`
      : `Kestrel has not loaded fiscal notes from ${state}'s ${office.office} yet.`;
  }
  if (FISCAL_NONE.includes(a)) return `${state} does not publish fiscal notes.`;
  if (FISCAL_BLOCKED.includes(a)) return `${state}'s legislative website restricts automated access, so Kestrel cannot show its fiscal notes.`;
  return `Kestrel does not track ${state} fiscal notes yet.`;
}
