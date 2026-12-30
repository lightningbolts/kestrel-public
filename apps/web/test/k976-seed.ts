// One Washington bill that many organizations lobbied on (K-976), for the paging tests: periods and
// names tie, names and filing lists differ in length so rows differ in height, and the stored row
// says how many there are, as the rollup leaves it.
import type { Client } from "pg";
import { WA_ID } from "./shared-fixtures-setup";

export type BusyBill = { id: string; path: string; sessionId: string; chamberId: string };

export async function seedBusyBill(c: Client, t: string, orgs: number): Promise<BusyBill> {
  const chamber = await c.query<{ id: string }>("select id from core.chambers where jurisdiction_id = $1 and kind = 'upper'", [WA_ID]);
  const session = `2095-2096-${t}`;
  const s = await c.query<{ id: string }>(
    `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date)
     values ($1, $2, '2095-96 Regular Session', 'biennium', true, '2095-01-11', '2095-04-25') returning id`,
    [WA_ID, session],
  );
  const b = await c.query<{ id: string }>(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage,
       introduced_on, last_action_on, content_hash, changed_at)
     values ($1, $2, $3, 'SB', 9760, 'SB 9760', 'Concerning a very busy bill', 'in_committee', '2095-01-12', '2095-02-01', '\\x01', now()) returning id`,
    [WA_ID, s.rows[0]!.id, chamber.rows[0]!.id],
  );
  const id = b.rows[0]!.id;
  await c.query(
    `insert into core.orgs (name, normalized_name)
     select n, lower(n) from (select 'Busy ' || $1 || ' ' || g || case when g % 7 = 0
       then ' Association of Independent Community Pharmacies and Rural Hospital Districts of the Northwest' else ' Alliance' end as n
       from generate_series(1, $2::int) g) x`,
    [t, orgs],
  );
  await c.query(
    `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods, filing_count, filings)
     select o.id, $1, $2, '2095-01-01', make_date(2095 + (o.n % 2)::int, 1, 1), make_date(2095 + (o.n % 2)::int, 12, 31), 1, 1 + (o.n % 6)::int,
            (select jsonb_agg(jsonb_build_object('start', '2096-0' || k || '-01', 'filer', 'Firm of Record ' || k, 'key', 'pdc-K976',
                                                 'url', 'https://reports.example/' || o.n || '/' || k)) from generate_series(1, 1 + (o.n % 6)::int) k)
       from (select id, row_number() over (order by id) as n from core.orgs where name like 'Busy ' || $3 || ' %') o`,
    [id, WA_ID, t],
  );
  await c.query("insert into core.lobby_bill_summaries (bill_id, jurisdiction_id, orgs, firms, lobbyists) values ($1, $2, $3, 1, 0)", [id, WA_ID, orgs]);
  return { id, path: `/bills/wa/${session}/sb-9760`, sessionId: s.rows[0]!.id, chamberId: chamber.rows[0]!.id };
}

export async function removeBusyBill(c: Client, t: string, bill: BusyBill | null): Promise<void> {
  if (bill) {
    await c.query("delete from core.lobby_bill_summaries where bill_id = $1", [bill.id]);
    await c.query("delete from core.lobby_org_bills where bill_id = $1", [bill.id]);
    await c.query("delete from core.bills where id = $1", [bill.id]);
    await c.query("delete from core.sessions where id = $1", [bill.sessionId]);
  }
  await c.query("delete from core.orgs where name like 'Busy ' || $1 || ' %'", [t]);
}
