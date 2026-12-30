// One Washington bill shaped like the owner's example (K-1029): 45 organizations whose PDC reports name
// it, the stored summary the bill page's connections panel reads (decision 0873), with filers named as
// PDC files them (a trailing "*"), and one hearing where twelve organizations signed in, pro, con, and
// other. Names are real-shaped; the tag lives only in normalized_name, so cleanup finds every row.
import type { Client } from "pg";
import { WA_ID } from "./shared-fixtures-setup";

export type ShapedBill = {
  id: string;
  path: string;
  sessionId: string;
  orgIds: string[];
  title: string;
  /** The tag in this bill's rows (in names that are not shown), so one bill's removal leaves the others'. */
  key: string;
};

const LOBBY_NAMES = [
  "WA OIL MARKETERS ASSN",
  "ASSOCIATION OF WASHINGTON BUSINESS",
  "WASHINGTON STATE LABOR COUNCIL AFL-CIO",
  "PUGET SOUND ENERGY",
  "WESTERN STATES PETROLEUM ASSOCIATION",
  "NW GROCERY ASSN",
  "WASHINGTON PUBLIC PORTS ASSOCIATION",
  "AVISTA CORPORATION",
];
const FILERS = [
  "GORDON THOMAS HONEYWELL GOV AFFAIRS*",
  "STRATEGIES 360*",
  "Pacific Northwest Public Affairs",
  "MCBRIDE PUBLIC AFFAIRS*",
];
const SIGNED = [
  ["Climate Solutions", "pro", 4],
  ["Washington Environmental Council", "pro", 2],
  ["Sierra Club Washington State Chapter", "pro", 1],
  ["Washington Farm Bureau", "con", 3],
  ["Washington Trucking Associations", "con", 1],
  ["Association of Washington Cities", "other", 1],
  ["Front and Centered", "pro", 6],
  ["Washington Realtors", "con", 2],
  ["Puget Sound Sage", "pro", 1],
  ["Independent Business Association", "con", 1],
  ["Washington State Dairy Federation", "other", 2],
  ["Washington Conservation Action", "pro", 1],
] as const;

/** `number`, `orgs`, `signed`: another bill of the same shape, with that many organizations (K-1029). */
export async function seedShapedBill(
  c: Client,
  t: string,
  { number = 1029, orgs = 45, signed = 12 } = {},
): Promise<ShapedBill> {
  const k = number === 1029 ? t : `${t}-${number}`;
  const chamber = await c.query<{ id: string }>(
    "select id from core.chambers where jurisdiction_id = $1 and kind = 'upper'",
    [WA_ID],
  );
  const session = `2097-2098-${k}`;
  const title = "Concerning motor vehicle fuel standards";
  const s = await c.query<{ id: string }>(
    `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date)
     values ($1, $2, '2097-98 Regular Session', 'biennium', true, '2097-01-11', '2097-04-25') returning id`,
    [WA_ID, session],
  );
  const b = await c.query<{ id: string }>(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage,
       introduced_on, last_action_on, content_hash, changed_at)
     values ($1, $2, $3, 'SB', $5, $6, $4, 'in_committee', '2097-01-12', '2097-02-01', '\\x01', now()) returning id`,
    [WA_ID, s.rows[0]!.id, chamber.rows[0]!.id, title, number, `SB ${number}`],
  );
  const id = b.rows[0]!.id;
  const names = Array.from(
    { length: orgs },
    (_, i) =>
      LOBBY_NAMES[i] ??
      `WASHINGTON ${["FUEL", "TRANSIT", "ENERGY", "FARM", "PORT"][i % 5]} COALITION ${i}`,
  );
  const orgIds: string[] = [];
  for (const [i, name] of names.entries()) {
    const o = await c.query<{ id: string }>(
      "insert into core.orgs (name, normalized_name) values ($1, $2) returning id",
      [name, `k1029 ${k} ${i}`],
    );
    orgIds.push(o.rows[0]!.id);
  }
  // Each organization: 1 to 9 filings, newest in 2026 or 2025.
  const rows = orgIds.map((orgId, i) => {
    const filings = 9 - (i % 9);
    const year = i % 3 === 0 ? 2025 : 2026;
    return {
      orgId,
      name: names[i]!,
      filings,
      last: `${year}-0${1 + (i % 9)}-01`,
      list: Array.from({ length: filings }, (_, k) => ({
        start: `${year}-0${1 + ((i + k) % 9)}-01`,
        filer: FILERS[(i + k) % FILERS.length],
        key: `pdc-K1029${(i + k) % FILERS.length}`,
        url: `https://reports.example/k1029/${i}/${k}`,
      })),
    };
  });
  for (const r of rows) {
    await c.query(
      `insert into core.lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period, last_period_end, periods, filing_count, filings)
       values ($1, $2, $3, '2025-01-01', $4, ($4::date + interval '1 month - 1 day')::date, 2, $5, $6)`,
      [r.orgId, id, WA_ID, r.last, r.filings, JSON.stringify(r.list)],
    );
  }
  const top = [...rows]
    .sort((a, b) => b.filings - a.filings || b.last.localeCompare(a.last))
    .slice(0, 8);
  if (rows.length)
    await c.query(
      `insert into core.lobby_bill_summaries (bill_id, jurisdiction_id, orgs, firms, lobbyists, top_orgs) values ($1, $2, $3, $4, 0, $5)`,
      [
        id,
        WA_ID,
        rows.length,
        FILERS.length,
        JSON.stringify(
          top.map((r) => ({
            orgId: r.orgId,
            name: r.name,
            filings: r.filings,
            last: r.last,
            start: r.list[0]!.start,
            filer: r.list[0]!.filer,
            url: r.list[0]!.url,
          })),
        ),
      ],
    );
  // One held hearing on the bill, with twelve organizations signed in (or `signed` of them).
  if (signed > 0) {
    const hearing = await c.query<{ id: string }>(
      `insert into core.hearings (jurisdiction_id, chamber_id, starts_at, status, source_key, content_hash)
     values ($1, $2, '2097-01-20T18:00:00Z', 'held', $3, '\\x00') returning id`,
      [WA_ID, chamber.rows[0]!.id, `k1029-${k}-hearing`],
    );
    const item = await c.query<{ id: string }>(
      `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing') returning id`,
      [hearing.rows[0]!.id, id],
    );
    for (const [i, [name, position, people]] of SIGNED.slice(
      0,
      signed,
    ).entries()) {
      const o = await c.query<{ id: string }>(
        "insert into core.orgs (name, normalized_name) values ($1, $2) returning id",
        [name, `k1029 ${k} s${i}`],
      );
      await c.query(
        `insert into core.testimony (hearing_item_id, bill_id, org_id, position, mode, people_count, source_key)
       values ($1, $2, $3, $4, 'position_only', $5, $6)`,
        [
          item.rows[0]!.id,
          id,
          o.rows[0]!.id,
          position,
          people,
          `k1029-${k}-${i}`,
        ],
      );
    }
  }
  return {
    id,
    path: `/bills/wa/${session}/sb-${number}`,
    sessionId: s.rows[0]!.id,
    orgIds,
    title,
    key: k,
  };
}

export async function removeShapedBill(
  c: Client,
  t: string,
  bill: ShapedBill | null,
): Promise<void> {
  if (bill) {
    await c.query("delete from core.testimony where bill_id = $1", [bill.id]);
    await c.query(
      "delete from core.hearings where id in (select hearing_id from core.hearing_items where bill_id = $1)",
      [bill.id],
    );
    await c.query("delete from core.lobby_bill_summaries where bill_id = $1", [
      bill.id,
    ]);
    await c.query("delete from core.lobby_org_bills where bill_id = $1", [
      bill.id,
    ]);
    await c.query("delete from core.bills where id = $1", [bill.id]);
    await c.query("delete from core.sessions where id = $1", [bill.sessionId]);
  }
  await c.query("delete from core.orgs where normalized_name like $1", [
    `k1029 ${bill?.key ?? t} %`,
  ]);
}
