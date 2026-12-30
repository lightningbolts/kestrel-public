// Vitest global setup for test/k972-lobbying-template.test.tsx (K-972). Runs once, before any test
// file connects, because Postgres copies a template database only while nobody is connected to it.
//
// 1. Copies the migrated database (KESTREL_DB_NAME) to a scratch one, so the real rollup, which
//    rewrites every lobbying rollup row, never touches the other test files' hand-made rows.
// 2. Loads base rows as the superuser, standing in for the loaders (AGENTS.md rule 2): two
//    Washington years of L-2 reports (one amended source removed, one lobbyist's own funds) and
//    two federal quarters of LD-2 filings (one amended). No subcontract and no self-filing, so
//    plain SQL over the base tables is the oracle.
// 3. Runs the real rollup (python -m kestrel_ingest.lobbying.rollups) as kestrel_normalizer.
// Teardown drops the scratch database.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { Client } from "pg";

const db = process.env.KESTREL_DB_NAME ?? "kestrel";
const host = process.env.KESTREL_DB_HOST ?? "localhost";
export const LOBBY_DB = `${db}_lobbyweb`;
const ROOT = fileURLToPath(new URL("../../../", import.meta.url));

const WA = "ocd-jurisdiction/country:us/state:wa/government";
const US = "ocd-jurisdiction/country:us/government";
const OR = "ocd-jurisdiction/country:us/state:or/government";

async function sql(database: string, text: string, params: unknown[] = []): Promise<void> {
  const c = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${database}` });
  await c.connect();
  try {
    await c.query(text, params);
  } finally {
    await c.end();
  }
}

/** The seed: every row is plain, so the totals can be checked with one query over the base tables. */
const SEED = `
insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name) values
  ('${WA}', 'state', 'Washington', 'wa', 'America/Los_Angeles', 'Washington State Legislature'),
  ('${US}', 'federal', 'United States', 'us', 'America/New_York', 'Congress')
on conflict do nothing;
insert into core.orgs (id, name, normalized_name) values
  ('00000000-0000-4972-8000-000000000001', 'Evergreen Growers', 'evergreen growers'),
  ('00000000-0000-4972-8000-000000000002', 'Harbor Freight Council', 'harbor freight council'),
  ('00000000-0000-4972-8000-000000000003', 'Cascade Tech Alliance', 'cascade tech alliance'),
  ('00000000-0000-4972-8000-000000000004', 'Beacon Energy', 'beacon energy'),
  ('00000000-0000-4972-8000-000000000005', 'Summit Health Network', 'summit health network'),
  ('00000000-0000-4972-8000-000000000006', 'Firm One LLP', 'firm one llp'),
  ('00000000-0000-4972-8000-000000000007', 'Firm Two Advisors', 'firm two advisors');

-- Washington: 2024 and 2025, monthly L-2 rows. Row 5 is removed from its report; row 6 is the
-- lobbyist's own funds (in the Washington total, never an organization's).
insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name, period_start, period_end,
    compensation, expenses, subjects, source_key, filer_pdc_id, report_id, own_funds, source_url, content_hash, removed_at)
select '${WA}', o, 'client', 'Lobbyist ' || f, d, (d + interval '1 month - 1 day')::date, comp, exp, '{Health,Taxes}',
       'k972:' || k, f, 7000 + k, own, 'https://my.pdc.wa.gov/l2/' || (7000 + k), 'x', removed
  from (values
    (1, '00000000-0000-4972-8000-000000000001'::uuid, 'F1', date '2024-02-01', 1000.00, 100.00, false, null::timestamptz),
    (2, '00000000-0000-4972-8000-000000000001'::uuid, 'F1', date '2024-03-01', 2000.00, null, false, null),
    (3, '00000000-0000-4972-8000-000000000002'::uuid, 'F2', date '2024-03-01', 4500.50, 250.25, false, null),
    (4, '00000000-0000-4972-8000-000000000001'::uuid, 'F1', date '2025-02-01', 1500.00, 100.00, false, null),
    (5, '00000000-0000-4972-8000-000000000002'::uuid, 'F2', date '2025-02-01', 9999.00, 1.00, false, now()),
    (6, null, 'F3', date '2025-03-01', 700.00, 70.00, true, null),
    (7, '00000000-0000-4972-8000-000000000003'::uuid, 'F2', date '2025-03-01', 8000.00, 400.00, false, null),
    (8, '00000000-0000-4972-8000-000000000002'::uuid, 'F2', date '2025-04-01', 3000.00, 0.00, false, null)
  ) as r(k, o, f, d, comp, exp, own, removed);
-- Washington 2026, January to October: a year in progress (the November and December reports are
-- not all due; December's is due January 15, 2027).
insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name, period_start, period_end,
    compensation, expenses, subjects, source_key, filer_pdc_id, report_id, own_funds, source_url, content_hash)
select '${WA}', o, 'client', 'Lobbyist F1', make_date(2026, m, 1), (make_date(2026, m, 1) + interval '1 month - 1 day')::date,
       1000.00 * m, 10.00, '{Health}', 'k972-26:' || o || ':' || m, 'F1', 8000 + m, false, 'https://my.pdc.wa.gov/l2/' || (8000 + m), 'x'
  from generate_series(1, 10) m,
       (values ('00000000-0000-4972-8000-000000000001'::uuid), ('00000000-0000-4972-8000-000000000002'::uuid)) as t(o);

-- Federal: 2025 Q1 and Q2. Firm 1 files Q1 for client 1, then amends it (the amendment counts alone).
insert into core.lda_registrants (id, name, org_id, content_hash) values
  (9101, 'Firm One LLP', '00000000-0000-4972-8000-000000000006', 'x'),
  (9102, 'Firm Two Advisors', '00000000-0000-4972-8000-000000000007', 'x');
insert into core.lda_clients (id, registrant_id, name, org_id, self_select, content_hash) values
  (9201, 9101, 'Beacon Energy', '00000000-0000-4972-8000-000000000004', false, 'x'),
  (9202, 9101, 'Summit Health Network', '00000000-0000-4972-8000-000000000005', false, 'x'),
  (9203, 9102, 'Evergreen Growers', '00000000-0000-4972-8000-000000000001', false, 'x');
insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity, filing_year, filing_period,
    period_start, period_end, registrant_id, client_id, income, expenses, posted_at, document_url, content_hash)
select u::uuid, t, 'report', t like '%A', false, extract(year from s)::int, p, s, e, r, c, inc, null, posted::timestamptz, 'https://lda.gov/filings/' || u || '/', 'x'
  from (values
    ('00000000-0000-4972-8000-0000000a0001', 'Q1',  'first_quarter',  date '2025-01-01', date '2025-03-31', 9101, 9201, 10000.00, '2025-04-10'),
    ('00000000-0000-4972-8000-0000000a0002', 'Q1A', 'first_quarter',  date '2025-01-01', date '2025-03-31', 9101, 9201, 12000.00, '2025-04-18'),
    ('00000000-0000-4972-8000-0000000a0003', 'Q1',  'first_quarter',  date '2025-01-01', date '2025-03-31', 9101, 9202, 30000.00, '2025-04-11'),
    ('00000000-0000-4972-8000-0000000a0004', 'Q2',  'second_quarter', date '2025-04-01', date '2025-06-30', 9101, 9201, 15000.00, '2025-07-10'),
    ('00000000-0000-4972-8000-0000000a0005', 'Q2',  'second_quarter', date '2025-04-01', date '2025-06-30', 9102, 9203, 5000.00,  '2025-07-12'),
    ('00000000-0000-4972-8000-0000000a0006', 'Q3',  'third_quarter',  date '2026-07-01', date '2026-09-30', 9101, 9201, 8000.00,  '2026-10-10'),
    ('00000000-0000-4972-8000-0000000a0007', 'Q4',  'fourth_quarter', date '2026-10-01', date '2026-12-31', 9101, 9201, 9000.00,  '2026-12-10')
  ) as f(u, t, p, s, e, r, c, inc, posted);
insert into core.lda_activities (filing_uuid, ordinal, issue_code, description, government_entities)
select filing_uuid, 1, 'TAX', 'Taxes', array['HOUSE OF REPRESENTATIVES'] from core.lda_filings
 where filing_uuid::text like '00000000-0000-4972-8000-0000000a%';

-- Oregon: a state added as data (K-957's state-reports source). Evergreen Growers lobbies there too, so
-- one organization has Washington and Oregon reports, with issues and offices lobbied named.
insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name) values
  ('${OR}', 'state', 'Oregon', 'or', 'America/Los_Angeles', 'Oregon Legislative Assembly')
on conflict do nothing;
insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name, period_start, period_end,
    compensation, expenses, subjects, lobbied, source_key, filer_key, source_url, content_hash)
select '${OR}', o, c, l, d, (d + interval '1 month - 1 day')::date, comp, exp, '{Forestry,Water}', '{Legislature}',
       'k972-or:' || k, f, 'https://example.test/or/' || k, 'x'
  from (values
    (1, '00000000-0000-4972-8000-000000000001'::uuid, 'Evergreen Growers', 'Oregon Firm', 'or-100', date '2025-02-01', 2000.00, 50.00),
    (2, '00000000-0000-4972-8000-000000000001'::uuid, 'Evergreen Growers', 'Oregon Firm', 'or-100', date '2025-03-01', 3000.00, null),
    (3, '00000000-0000-4972-8000-000000000003'::uuid, 'Cascade Tech Alliance', 'Oregon Firm', 'or-100', date '2025-03-01', 4000.00, 0.00)
  ) as r(k, o, c, l, f, d, comp, exp);
insert into core.lobby_sources (jurisdiction_id, adapter, read_at) values ('${WA}', 'wa-pdc', null), ('${US}', 'us-lda', null), ('${OR}', 'or-sos', null)
on conflict (jurisdiction_id) do nothing;
insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version, finished_at) values
  ('wa-pdc', '${WA}', 'backfill', 'succeeded', 't', '2026-12-20T18:30:00Z'),
  ('us-lda', '${US}', 'backfill', 'succeeded', 't', '2026-12-21T12:15:00Z'),
  ('or-sos', '${OR}', 'backfill', 'succeeded', 't', '2026-12-21T20:00:00Z');
`;

export async function setup(): Promise<void> {
  await sql("postgres", `drop database if exists "${LOBBY_DB}" with (force)`);
  await sql("postgres", `create database "${LOBBY_DB}" template "${db}"`);
  await sql(LOBBY_DB, SEED);
  execFileSync("uv", ["run", "--frozen", "python", "-m", "kestrel_ingest.lobbying.rollups", "--force"], {
    cwd: `${ROOT}services/ingest`,
    env: {
      ...process.env,
      KESTREL_NORMALIZER_DATABASE_URL: `postgres://kestrel_normalizer:kestrel_normalizer@${host}:5432/${LOBBY_DB}`,
    },
    stdio: ["ignore", "ignore", "inherit"],
    timeout: 120_000,
  });
}

export async function teardown(): Promise<void> {
  await sql("postgres", `drop database if exists "${LOBBY_DB}" with (force)`);
}
