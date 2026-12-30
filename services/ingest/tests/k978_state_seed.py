"""Colorado, Illinois and Texas lobbying in a scratch database, for the web app's K-978 tests.

    KESTREL_NORMALIZER_DATABASE_URL=... python tests/k978_state_seed.py [--no-rollup]

K-959's recorded fixtures go through the real loader and the real rollup, so no rollup row is
written by hand. Every bill the Colorado fixtures name is stored first, with the sessions they
belong to. One organization that Colorado names is also given a Washington report, so a page has a
client that reports in two places. One Colorado bill, HB 9780, is named by 60 made-up clients,
through the loader's own linking, so its Lobbying section has a pager. Prints the ids the tests ask
for, as JSON.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pg8000.dbapi

ROOT = Path(__file__).parents[3]
sys.path[:0] = [str(ROOT), str(Path(__file__).parent)]

from kestrel_ingest.backfill.rawstore import DirStore  # noqa: E402
from kestrel_ingest.backfill.seed import ensure_state  # noqa: E402
from kestrel_ingest.lobbying import rollups  # noqa: E402
from kestrel_ingest.lobbying.states import base  # noqa: E402
from kestrel_ingest.lobbying.states.colorado import bill  # noqa: E402
from test_k959_state_lobbying import (  # noqa: E402
    TX,
    Site,
    add_bill,
    add_session,
    co,
    il,
    load,
    one,
    query,
    recorded,
)  # fmt: skip

WA = "ocd-jurisdiction/country:us/state:wa/government"
YEARS = range(2018, 2027)


def connect() -> Any:
    url = urlsplit(os.environ["KESTREL_NORMALIZER_DATABASE_URL"])
    return pg8000.dbapi.connect(
        host=url.hostname or "localhost", port=url.port or 5432, database=url.path[1:],
        user=url.username, password=url.password,
    )  # fmt: skip


BUSY = """
with o as (
  insert into core.orgs (name, normalized_name)
  select 'Busy Bill Client ' || lpad(n::text, 2, '0'), 'busy bill client ' || n
  from generate_series(1, 60) n returning id, name)
insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name,
  period_start, period_end, compensation, source_key, filer_key, filer_state_id, positions,
  bills_as_written, content_hash)
select %s, o.id, o.name, 'Busy Bill Firm', m.d, (m.d + interval '1 month - 1 day')::date,
  100 * right(o.name, 2)::int, 'k978:busy:' || o.name || m.d, 'co-9780', '9780',
  jsonb_build_array(jsonb_build_object('session', '2026A', 'type', 'HB', 'number', 9780,
    'position', w.position, 'as_written', w.words)), '{HB26-9780}', 'x'
from o cross join (values (0, date '2026-02-01'), (1, date '2026-03-01')) m(k, d)
cross join lateral (
  select case (right(o.name, 2)::int + case when right(o.name, 1) = '5' then m.k else 0 end) %% 4
    when 0 then 'support' when 1 then 'oppose' when 2 then 'monitor' else 'amend' end) p(position)
cross join lateral (
  select p.position, case p.position when 'support' then 'Supporting 02/03/2026 to 06/30/2026'
    when 'oppose' then 'Opposing 02/03/2026 to 06/30/2026'
    when 'monitor' then 'Monitoring 02/03/2026 to 06/30/2026'
    else 'Amending 02/03/2026 to 06/30/2026' end) w(position, words)
"""


# One client that reports in Colorado and Washington, for the parts of a page that depend on size:
# 25 bills, so Colorado's years are drawn as bars; a year where one report is most of the total, one
# with a report that gave no amount, one with nothing but such a report, and one of a
# subcontractor's pay alone; and a Washington year with one very large report.
CHART = """
with o as (
  insert into core.orgs (name, normalized_name) values ('Busy Chart Client', 'busy chart client')
  returning id, name)
insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name,
  period_start, period_end, compensation, expenses, passed_through, source_key, source_url,
  filer_key, filer_state_id, filer_pdc_id, report_id, positions, content_hash, changed_at)
select %s || x.st || '/government', o.id, o.name, x.firm,
  x.d, (x.d + interval '1 month - 1 day')::date,
  x.pay, null, x.sub, 'k978:chart:' || x.st || x.d, 'https://example.test/' || x.st || '/' || x.d,
  case when x.st = 'co' then 'co-9781' end, case when x.st = 'co' then '9781' end,
  case when x.st = 'wa' then 'F9' end, case when x.st = 'wa' then 97800 + x.k end,
  case when x.d = '2026-02-01' and x.st = 'co' then (select jsonb_agg(jsonb_build_object('session',
    '2026A', 'type', 'HB', 'number', n, 'position', 'support', 'as_written', 'Supporting'))
    from generate_series(9701, 9725) n) else '[]' end, 'x', '2026-12-01'
from o cross join (values
  (1, 'co', 'Chart Firm', date '2023-02-01', 4000.00, false),
  (2, 'co', 'Chart Firm', date '2023-03-01', null, false),
  (3, 'co', 'Chart Firm', date '2024-02-01', 500.00, false),
  (4, 'co', 'Chart Firm', date '2024-03-01', 700.00, false),
  (5, 'co', 'Chart Firm', date '2024-04-01', 20000.00, false),
  (6, 'co', 'Chart Firm', date '2025-02-01', null, false),
  (7, 'co', 'Chart Firm', date '2026-02-01', 3000.00, true),
  (8, 'wa', 'Lobbyist F9', date '2026-02-01', 2000.00, false),
  (9, 'wa', 'Lobbyist F9', date '2026-03-01', 2000.00, false),
  (10, 'wa', 'Lobbyist F9', date '2026-04-01', 2000.00, false),
  (11, 'wa', 'Lobbyist F9', date '2026-09-01', 10000286.00, false)
) x(k, st, firm, d, pay, sub)
"""


def seed(conn: Any) -> dict[str, Any]:
    for state in (co(), il(), TX()):
        ensure_state(conn, state.abbr)
        for year in YEARS:
            add_session(conn, state.jurisdiction, f"{year}A", "regular", date(year, 1, 10))
    conn.commit()
    colorado = co().jurisdiction
    named = {
        (b["session"], b["type"], b["number"])
        for row in recorded(Site("co"), "sche-yqzf")
        if (b := bill(row["billnumber"], date(2026, 2, 1)))
    }
    for session, kind, number in sorted(named):
        add_bill(conn, colorado, session, kind, number)
    with tempfile.TemporaryDirectory() as raw:
        for state in (co(), il(), TX()):
            load(conn, DirStore(Path(raw)), state, Site(state.abbr))
            rollups.register(conn, state.jurisdiction, state.source)
    rollups.register(conn, WA, "wa-pdc")
    busy = add_bill(conn, colorado, "2026A", "HB", 9780)
    query(conn, BUSY, colorado)
    for number in range(9701, 9726):
        add_bill(conn, colorado, "2026A", "HB", number)
    query(conn, CHART, "ocd-jurisdiction/country:us/state:")
    chart = one(conn, "select id::text from core.orgs where normalized_name = 'busy chart client'")
    base.link_bills(conn.cursor(), colorado)
    conn.commit()
    both = one(
        conn,
        "select org_id::text from core.lobby_reports where jurisdiction_id = %s and org_id is not"
        " null and jsonb_array_length(positions) > 0 and source_key like 'co%%'"
        " group by org_id order by count(*) desc, org_id limit 1",
        colorado,
    )
    query(
        conn,
        "insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw, lobbyist_name,"
        " period_start, period_end, compensation, expenses, subjects, source_key, filer_pdc_id,"
        " report_id, source_url, content_hash) values (%s, %s, 'client', 'Lobbyist F1',"
        " '2025-02-01', '2025-02-28', 1200, 0, '{Health}', 'k978:wa', 'F1', 9780,"
        " 'https://my.pdc.wa.gov/l2/9780', 'x')",
        WA, both,
    )  # fmt: skip
    return {"both": both, "busy": busy, "chart": chart, "bills": len(named)}


if __name__ == "__main__":
    connection = connect()
    try:
        found = seed(connection)
        if "--no-rollup" not in sys.argv:
            rollups.refresh(connection, force=True)
        print(json.dumps(found))
    finally:
        connection.close()
