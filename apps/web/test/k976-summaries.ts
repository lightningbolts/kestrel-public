// The three reads billEdges made before K-976 (decision 0873), kept word for word: a bill's lobbying
// read from every filing on it. Tests compare the stored row with them, and tests that seed
// core.lobby_org_bills by hand, with no rollup run, fill core.lobby_bill_summaries from them.
import type { ClientBase } from "pg";

const US_ID = "ocd-jurisdiction/country:us/government";
const LDA_LATEST = `f.kind <> 'registration' and not exists (
         select 1 from core.lda_filings g
          where g.registrant_id = f.registrant_id and g.client_id = f.client_id
            and g.filing_year = f.filing_year and g.filing_period = f.filing_period
            and g.kind <> 'registration'
            and (g.posted_at, g.filing_uuid) > (f.posted_at, f.filing_uuid))`;

const ORGS = `with top as (
       select org_id, jurisdiction_id, filing_count, last_period, filings->0 as newest, count(*) over () as total
         from core.lobby_org_bills
        where bill_id = $1
        order by filing_count desc, last_period desc, org_id
        limit $2
     )
     select top.org_id as "orgId", o.name, top.jurisdiction_id as j, top.filing_count as "filingCount",
            top.last_period::text as "lastPeriod", top.newest, top.total::int as total
       from top join core.orgs o on o.id = top.org_id
      order by top.filing_count desc, top.last_period desc, top.org_id`;

const FIRMS = `with k as (
       select f->>'key' as key, min(f->>'filer') as name, count(*)::int as n, max(f->>'start') as start,
              (array_agg(f->>'url' order by f->>'start' desc nulls last))[1] as url, min(lob.jurisdiction_id) as j
         from core.lobby_org_bills lob cross join lateral jsonb_array_elements(lob.filings) f
        where lob.bill_id = $1 and f->>'key' is not null
        group by f->>'key'
     )
     select key, name, n, url, start, j, (count(*) over ())::int as total from k
      order by n desc, start desc nulls last, key
      limit $2`;

const LOBBYISTS = `with m as (
       select filing_uuid, ordinal from core.lda_bill_mentions where bill_id = $1
     ), k as (
       select al.lobbyist_id, count(distinct f.filing_uuid)::int as n, max(f.period_start)::text as start,
              (array_agg(f.document_url order by f.posted_at desc, f.filing_uuid desc))[1] as url
         from m
         join core.lda_filings f on f.filing_uuid = m.filing_uuid and ${LDA_LATEST}
         join core.lda_activity_lobbyists al on al.filing_uuid = m.filing_uuid and al.ordinal = m.ordinal
        group by al.lobbyist_id
     )
     select 'lda-lobbyist-' || k.lobbyist_id as key, lb.name, k.n, k.url, k.start, $2::text as j,
            (count(*) over ())::int as total
       from k join core.lda_lobbyists lb on lb.id = k.lobbyist_id
      order by k.n desc, k.start desc nulls last, key
      limit $3`;

type Newest = { start?: string; filer?: string; url?: string } | null;
export type OldOrg = { orgId: string; name: string; j: string; filingCount: number; lastPeriod: string; newest: Newest; total: number };
export type OldFiler = { key: string; name: string; n: number; url: string | null; start: string | null; j: string; total: number };

export async function oldBillReads(c: ClientBase, billId: string): Promise<{ orgs: OldOrg[]; firms: OldFiler[]; lobbyists: OldFiler[] }> {
  return {
    orgs: (await c.query<OldOrg>(ORGS, [billId, 8])).rows,
    firms: (await c.query<OldFiler>(FIRMS, [billId, 4])).rows,
    lobbyists: (await c.query<OldFiler>(LOBBYISTS, [billId, US_ID, 4])).rows,
  };
}

/** Writes each bill's stored row, as the rollup would, from the rows a test seeded. */
export async function fillBillSummaries(c: ClientBase, billIds: string[]): Promise<void> {
  const filer = (r: OldFiler) => ({ key: r.key, name: r.name, reports: r.n, start: r.start, url: r.url });
  for (const id of billIds) {
    const { orgs, firms, lobbyists } = await oldBillReads(c, id);
    const j = orgs[0]?.j ?? lobbyists[0]?.j;
    if (!j) continue;
    await c.query(
      `insert into core.lobby_bill_summaries (bill_id, jurisdiction_id, orgs, firms, lobbyists, top_orgs, top_firms, top_lobbyists)
       values ($1, $2, $3, $4, $5, $6, $7, $8)
       on conflict (bill_id) do update set orgs = excluded.orgs, firms = excluded.firms, lobbyists = excluded.lobbyists,
         top_orgs = excluded.top_orgs, top_firms = excluded.top_firms, top_lobbyists = excluded.top_lobbyists`,
      [
        id, j, orgs[0]?.total ?? 0, firms[0]?.total ?? 0, lobbyists[0]?.total ?? 0,
        JSON.stringify(orgs.map((r) => ({
          orgId: r.orgId, name: r.name, filings: r.filingCount, last: r.lastPeriod,
          start: r.newest?.start ?? null, filer: r.newest?.filer ?? null, url: r.newest?.url ?? null,
        }))),
        JSON.stringify(firms.map(filer)),
        JSON.stringify(lobbyists.map(filer)),
      ],
    );
  }
}
