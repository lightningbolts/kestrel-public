"""Washington PDC lobbying open data (K-245, decision 0329), from recorded fixtures only (AGENTS.md
rule 14): bill numbers, org names, the L-2, L-1, and L-3 parsers, then the runner against a
scratch database: raw pages first, backfill silence, idempotency, an amendment's change, an older
report, org matching and the review queue, and the bill links.

The fixtures in tests/fixtures/wa_pdc were recorded once with
`python -m kestrel_ingest.lobbying.record`: every page a first load from 2026-11-21 asks for in
pages of 50 rows (83 L-2 reports, 31 of them amendments, 128 registrations, 388 employer years);
one page of L-2 reports in each report_data format (2.0 from February 2025, 1.0 from February
2024, 0.9 from February 2019) for the parser; and the 296 registrations the recorded reports name,
which the database tests load first, as earlier runs would have.
"""

from __future__ import annotations

import gzip
import json
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.identity import WA
from kestrel_ingest.lobbying import live, pdc, record, store
from kestrel_ingest.lobbying.orgs import OrgMatcher, normalize_org_name
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "wa_pdc"
MANIFEST = json.loads((FIXTURES / "manifest.json").read_text())
SIZE = record.PAGE_SIZE


def fixture(name: str) -> list[dict[str, Any]]:
    return pdc.decode(gzip.decompress((FIXTURES / name).read_bytes()))


def pages(dataset: str) -> list[str]:
    names = [n for n in MANIFEST if n.startswith(dataset)]
    return sorted(names, key=lambda n: int(n.rsplit("-", 1)[1].split(".")[0]))


def all_rows(dataset: str) -> list[dict[str, Any]]:
    return [row for name in pages(dataset) for row in fixture(name)]


# --- pure parsing -----------------------------------------------------------------------------


def test_the_manifest_names_the_runners_own_requests() -> None:
    for dataset in pdc.DATASETS:
        names = pages(dataset)
        assert names
        for i, name in enumerate(names):
            assert MANIFEST[name]["url"] == pdc.page_url(dataset, record.FLOOR, i * SIZE, SIZE)
        assert len(fixture(names[-1])) < SIZE  # the last page is short: the load ends there


@pytest.mark.parametrize(
    ("text", "bare", "numbers"),
    [
        ("SB5796", True, [5796]),
        ("ESSB5167", True, [5167]),
        ("E2SHB 1001", False, [1001]),
        ("5083, 1686, 1881", True, [5083, 1686, 1881]),
        ("5083, 1686, 1881", False, [5083, 1686, 1881]),  # nothing but bill numbers
        ("2026", False, []),  # one bare number in an issue could be a year
        ("Paid 1500 in 2025", False, []),
        ("Budget 2025", False, []),
        ("House Bill 1110 and Senate Bill 5001", False, [1110, 5001]),
        ("S.B. 5001; H.B. 1110", False, [5001, 1110]),
        ("HB 999", True, []),  # Washington numbers have four digits
        ("$1500 for printing", True, []),
        ("HB 1110, HB 1110", True, [1110]),
        ("5083, 1686 and 1881", False, [5083, 1686, 1881]),
        ("2025 budget", False, []),
    ],
)
def test_bill_numbers(text: str, bare: bool, numbers: list[int]) -> None:
    assert pdc.bill_numbers(text, bare=bare) == numbers


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("WA LOW-INCOME HOUSING ALLIANCE", "wa low income housing alliance"),
        ("Washington Low Income Housing Alliance, Inc.", "washington low income housing alliance"),
        ("Elevance Health, and its Affiliates", "elevance health"),
        ("CITY OF KIRKLAND (contracted through BMcConsulting)", "city of kirkland"),
        ("The Boeing Company", "boeing"),
        ("AT&T Services, Inc.", "at and t services"),
        ("Assn. of Washington Cities", "assn of washington cities"),
        ("Acme Holdings, Inc. and its Subsidiaries", "acme holdings"),
    ],
)
def test_org_names_normalize(raw: str, normalized: str) -> None:
    assert normalize_org_name(raw) == normalized


def test_an_l2_report_splits_by_funding_source() -> None:
    rows = fixture("session-sample.json.gz")
    parsed = [p for p in (pdc.parse_report(r) for r in rows) if p is not None]
    assert parsed
    for row, rep in zip(rows, (pdc.parse_report(r) for r in rows), strict=True):
        if rep is None:
            continue
        data = json.loads(row["report_data"])
        total = sum((pdc.money(c["amount"]) or Decimal(0)) for c in data.get("compensation") or [])
        assert sum((s.compensation or Decimal(0)) for s in rep.sources) == total
        assert len({s.source_key for s in rep.sources}) == len(rep.sources)
        for s in rep.sources:
            assert s.period_start.isoformat() == data["period_start"]
            assert s.own_funds == (s.employer_pdc_id == rep.filer_pdc_id)
            assert s.own_funds or s.registration_id
            assert s.source_url.endswith(f"/l2-report/{row['id']}")
    named = [s for p in parsed for s in p.sources if s.bill_numbers]
    assert named, "February 2025 reports name bills"
    for s in named:
        assert s.bills_as_written


def _drupal(item: dict[str, Any], name: str) -> Decimal:
    values = (item.get(name) or {}).get("und") or [{}]
    return pdc.money(values[0].get("value")) or Decimal(0)


def test_a_1_0_report_splits_by_funding_source_and_names_bills() -> None:
    rows = fixture("format-1.0-sample.json.gz")
    parsed = 0
    for row in rows:
        rep = pdc.parse_report(row)
        if rep is None:
            continue
        parsed += 1
        data = json.loads(row["report_data"])
        comp = (data.get("field_compensation") or {}).get("und") or []
        total = sum((_drupal(c, "field_amount") for c in comp), Decimal(0))
        assert sum((s.compensation or Decimal(0)) for s in rep.sources) == total
        assert all(s.period_start.isoformat() == "2024-02-01" for s in rep.sources)
        assert all(s.period_end.isoformat() == "2024-02-29" for s in rep.sources)
    assert parsed >= 30
    sources = [s for r in rows for p in [pdc.parse_report(r)] if p for s in p.sources]
    assert sum(len(s.bill_numbers) for s in sources) >= 50, "February 2024 reports name bills"
    assert any(s.subjects and s.lobbied for s in sources)


def test_a_0_9_legacy_report_carries_totals_per_employer() -> None:
    rows = fixture("format-0.9-sample.json.gz")
    parsed = 0
    for row in rows:
        rep = pdc.parse_report(row)
        if rep is None:
            continue
        parsed += 1
        data = json.loads(row["report_data"])
        totals = data["field_legacy_totals"]["und"]
        comp = sum((_drupal(t, "field_comp") for t in totals), Decimal(0))
        spent = sum((_drupal(t, f) for t in totals for f in pdc.LEGACY_EXPENSES), Decimal(0))
        assert sum((s.compensation or Decimal(0)) for s in rep.sources) == comp
        assert sum((s.expenses or Decimal(0)) for s in rep.sources) == spent
        assert all(not s.bill_numbers for s in rep.sources)  # legacy reports list no activity
    assert parsed >= 15


def test_a_source_id_is_the_registration_that_names_the_employer() -> None:
    named = {
        pdc.parse_employment(r).registration_id for r in fixture("named-registrations.json.gz")
    }
    sources = {s.registration_id for s in current_reports() if not s.own_funds}
    assert sources and sources <= named


def test_a_report_an_amendment_replaced_is_skipped() -> None:
    rows = all_rows(pdc.REPORTS)
    replaced = [r for r in rows if r.get("amended_by_report")]
    assert replaced
    assert all(pdc.parse_report(r) is None for r in replaced)


def test_registrations_and_employer_years_parse() -> None:
    for row in all_rows(pdc.EMPLOYMENTS):
        e = pdc.parse_employment(row)
        assert e.employer_pdc_id and e.lobbyist_pdc_id and 2016 <= e.year <= 2030
        assert all(1 <= m <= 12 for m in e.months)
    for row in all_rows(pdc.EMPLOYERS):
        y = pdc.parse_employer(row)
        assert y.source_key == f"{y.employer_pdc_id}-{y.year}"
        assert "employer_email" not in y.amounts  # contact details are not stored


# --- the runner, against a scratch database ---------------------------------------------------


class Site:
    """Answers each dataset's recorded pages by offset; `rows` overrides the reports."""

    def __init__(self, reports: list[dict[str, Any]] | None = None) -> None:
        self.reports = reports
        self.calls: list[str] = []

    def get(self, url: str, *, accept_gzip: bool = False) -> Response:
        self.calls.append(url)
        parts = urlsplit(url)
        dataset = parts.path.rsplit("/", 1)[1].removesuffix(".json")
        query = parse_qs(parts.query)
        offset, limit = int(query["$offset"][0]), int(query["$limit"][0])
        if dataset == pdc.REPORTS and self.reports is not None:
            body = json.dumps(self.reports[offset : offset + limit]).encode()
        else:
            name = f"{dataset}-{offset}.json.gz"
            if name not in MANIFEST:
                body = b"[]"
            else:
                body = gzip.decompress((FIXTURES / name).read_bytes())
        return Response(url, 200, "application/json", body)


@pytest.fixture
def conn() -> Iterator[Any]:
    """A scratch copy of the migrated database, as kestrel_normalizer (rule 2)."""
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_state(c, "wa")
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def raw_store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    conn.commit()
    return None if row is None else row[0]


def fetch(conn: Any, sql: str, *args: Any) -> list[Any]:
    cur = conn.cursor()
    cur.execute(sql, args)
    out = [list(r) for r in cur.fetchall()]
    conn.commit()
    return out


def seed_bills(conn: Any, numbers: list[int]) -> None:
    run_id = one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('wa-wslws', %s, 'backfill', 'succeeded', 't') returning id",
        WA,
    )
    session = one(conn, "select id from core.sessions where identifier = '2025-2026'")
    if session is None:
        session = one(
            conn,
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
            " values (%s, '2025-2026', '2025-2026 Regular Session', 'biennium', true) returning id",
            WA,
        )
    for n in numbers:
        bill_type = "HB" if n < 5000 else "SB"
        one(
            conn,
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            " identifier, title, stage, content_hash, changed_at, last_run_id)"
            " values (%s, %s, %s, %s, %s, 'A bill', 'introduced', %s, now(), %s) returning id",
            WA, session, bill_type, n, f"{bill_type} {n}", f"{bill_type}{n}".encode(), run_id,
        )  # fmt: skip


def current_reports() -> list[pdc.LobbyReport]:
    """The rows a load of the recorded reports should leave: per key, the newest report."""
    out: dict[str, pdc.LobbyReport] = {}
    for row in all_rows(pdc.REPORTS):
        parsed = pdc.parse_report(row)
        for s in parsed.sources if parsed else []:
            if s.source_key not in out or out[s.source_key].report_id < s.report_id:
                out[s.source_key] = s
    return list(out.values())


def named_bills() -> list[int]:
    """The bills the current reports name for a funding source whose registration is recorded."""
    named = {
        pdc.parse_employment(r).registration_id for r in fixture("named-registrations.json.gz")
    }
    return sorted(
        {n for s in current_reports() if s.registration_id in named for n in s.bill_numbers}
    )


def seed_registrations(conn: Any, raw_store: DirStore) -> set[int]:
    """Load the registrations the recorded reports name, as earlier runs would have."""
    name = "named-registrations.json.gz"
    body = gzip.decompress((FIXTURES / name).read_bytes())
    run_id = one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('wa-pdc', %s, 'backfill', 'succeeded', 't') returning id",
        WA,
    )
    raw = record_raw(
        conn, raw_store, run_id, pdc.SOURCE, MANIFEST[name]["url"], body, 200, "application/json"
    )
    cur = conn.cursor()
    matcher = OrgMatcher(cur)
    loaded = set()
    for row in pdc.decode(body):
        e = pdc.parse_employment(row)
        store.upsert_employment(
            cur, e, matcher.resolve(e.employer_pdc_id, e.employer_name_raw), raw.id, run_id
        )
        loaded.add(e.registration_id)
    conn.commit()
    return loaded


def load(conn: Any, raw_store: DirStore, site: Site | None = None) -> live.Run:
    return live.run_once(conn, site or Site(), raw_store, floor=record.FLOOR, page_size=SIZE)


def test_a_first_load_is_a_silent_backfill_with_raw_pages_first(
    conn: Any, raw_store: DirStore
) -> None:
    registered = seed_registrations(conn, raw_store)
    run = load(conn, raw_store)
    assert run.kind == "backfill" and not run.errors, run.errors
    assert one(conn, "select status from ingest.runs where id = %s", run.id) == "succeeded"
    assert one(conn, "select count(*) from ingest.raw_objects where run_id = %s", run.id) == len(
        [n for n in MANIFEST if n.startswith(pdc.DATASETS)]
    )
    assert one(conn, "select count(*) from core.lobby_employments") == len(
        {r["id"] for r in all_rows(pdc.EMPLOYMENTS) + fixture("named-registrations.json.gz")}
    )
    assert one(conn, "select count(*) from core.lobby_employer_years") == len(
        {r["id"] for r in all_rows(pdc.EMPLOYERS)}
    )
    expected = current_reports()
    assert one(conn, "select count(*) from core.lobby_reports where removed_at is null") == len(
        expected
    )
    by_key = {s.source_key: s for s in expected}
    for key, report_id, comp, org, employer in fetch(
        conn,
        "select source_key, report_id, compensation, org_id, employer_pdc_id"
        " from core.lobby_reports",
    ):
        rep = by_key[key]
        assert report_id == rep.report_id
        assert comp == rep.compensation
        # A funding source takes its employer and org from the registration the report names.
        assert (org is not None) == (rep.registration_id in registered)
        assert (employer is not None) == (rep.own_funds or rep.registration_id in registered)
    # Lobbying writes no events, so there is nothing to alert on (rule 5).
    # Every delivery comes from an event, so with no event there is no delivery.
    assert one(conn, "select count(*) from core.event_keys") == 0
    assert one(conn, "select count(*) from core.bill_events") == 0
    cursor = one(conn, "select cursor from ingest.cursors where adapter = 'wa-pdc'")
    assert set(cursor["datasets"]) == set(pdc.DATASETS)


def test_the_same_pages_twice_write_nothing(conn: Any, raw_store: DirStore) -> None:
    seed_registrations(conn, raw_store)
    seed_bills(conn, named_bills())
    load(conn, raw_store)
    before = fetch(conn, "select source_key, changed_at from core.lobby_reports order by 1")
    links = fetch(conn, "select * from core.lobby_bill_links order by 1, 2, 3")
    run = load(conn, raw_store)
    assert run.kind == "live" and not run.errors
    since = parse_qs(urlsplit(run_url(conn, run.id)).query)["$where"][0]
    assert ":updated_at >=" in since
    assert not any(
        k.endswith(("_added", "_changed", "_relinked", "_attached")) and v
        for k, v in run.counts.items()
    ), run.counts
    assert run.counts["bill_links_written"] == 0 and run.counts["bill_links_dropped"] == 0
    assert fetch(conn, "select source_key, changed_at from core.lobby_reports order by 1") == before
    assert fetch(conn, "select * from core.lobby_bill_links order by 1, 2, 3") == links


def run_url(conn: Any, run_id: int) -> str:
    return str(
        one(
            conn, "select url from ingest.raw_objects where run_id = %s order by id limit 1", run_id
        )
    )


def test_an_amendment_changes_its_rows_in_place(conn: Any, raw_store: DirStore) -> None:
    rows = all_rows(pdc.REPORTS)
    amended = {r["amends_report"] for r in rows if r.get("amends_report")}
    originals = [
        {k: v for k, v in r.items() if k != "amended_by_report"} for r in rows if r["id"] in amended
    ]
    assert originals, "the fixture holds reports and the amendments that replaced them"
    load(conn, raw_store, Site(reports=originals))  # the reports as they read before amendment
    first = dict(fetch(conn, "select source_key, content_hash from core.lobby_reports"))
    run = load(conn, raw_store)
    assert not run.errors, run.errors
    after = dict(fetch(conn, "select source_key, content_hash from core.lobby_reports"))
    changed = [k for k in first if k in after and bytes(first[k]) != bytes(after[k])]
    assert run.counts["report_rows_changed"] + run.counts["report_rows_removed"] >= len(changed) > 0
    newest = {s.source_key: s.report_id for s in current_reports()}
    for key, report_id, removed in fetch(
        conn, "select source_key, report_id, removed_at from core.lobby_reports"
    ):
        if removed is None:
            assert report_id == newest[key]
        else:
            assert key not in newest  # an amendment dropped this funding source


def test_an_older_report_never_overwrites_a_newer_one(conn: Any, raw_store: DirStore) -> None:
    load(conn, raw_store)
    rows = all_rows(pdc.REPORTS)
    amendment = next(r for r in rows if r.get("amends_report") and not r.get("amended_by_report"))
    original = next(r for r in rows if r["id"] == amendment["amends_report"])
    stale = {k: v for k, v in original.items() if k != "amended_by_report"}
    run = live.run_once(conn, Site(reports=[stale]), raw_store, floor=record.FLOOR, page_size=SIZE)
    assert run.counts["report_rows_older"] >= 1
    keys = [s.source_key for s in pdc.parse_report(stale).sources]
    ids = {
        r[0]
        for r in fetch(
            conn, "select report_id from core.lobby_reports where source_key = any(%s)", keys
        )
    }
    assert int(original["id"]) not in ids


def test_a_report_read_before_its_registration_takes_the_employer_later(
    conn: Any, raw_store: DirStore
) -> None:
    load(conn, raw_store)
    orphans = one(
        conn, "select count(*) from core.lobby_reports where not own_funds and org_id is null"
    )
    assert orphans > 0
    registered = seed_registrations(conn, raw_store)
    # The next daily run, which reads no report again. (A 10-minute check attaches the reports of
    # the registrations it changed: test_k1041_review.py.)
    run = live.run_once(
        conn, Site(reports=[]), raw_store, floor=record.FLOOR, page_size=SIZE, full=True
    )
    assert run.counts["report_rows_attached"] > 0, run.counts
    for reg, org, employer in fetch(
        conn,
        "select registration_id, org_id, employer_pdc_id from core.lobby_reports"
        " where not own_funds",
    ):
        assert (org is not None and employer is not None) == (reg in registered)


def test_employers_match_existing_orgs_and_close_names_wait_for_review(
    conn: Any, raw_store: DirStore
) -> None:
    rows = all_rows(pdc.EMPLOYMENTS)
    exact, close = rows[0], next(r for r in rows[1:] if r["employer_id"] != rows[0]["employer_id"])
    exact_org = one(
        conn,
        "insert into core.orgs (name, normalized_name) values (%s, %s) returning id",
        exact["employer_name"].upper(),
        normalize_org_name(exact["employer_name"]),
    )
    near = normalize_org_name(close["employer_name"]) + " foundation"
    near_org = one(
        conn,
        "insert into core.orgs (name, normalized_name) values (%s, %s) returning id",
        near,
        near,
    )
    run = load(conn, raw_store)
    assert not run.errors
    assert (
        one(conn, "select pdc_filer_id from core.orgs where id = %s", exact_org)
        == exact["employer_id"]
    )
    assert (
        one(conn, "select org_id from core.lobby_employments where source_key = %s", exact["id"])
        == exact_org
    )
    queued = fetch(
        conn,
        "select candidate_org_id, status from core.org_match_queue where source = 'wa-pdc'"
        " and normalized_name = %s",
        normalize_org_name(close["employer_name"]),
    )
    assert queued == [[near_org, "open"]]
    # Every employer resolves to exactly one org, through its PDC id.
    assert (
        one(
            conn,
            "select count(*) from (select employer_pdc_id from core.lobby_employments"
            " group by 1 having count(distinct org_id) > 1) x",
        )
        == 0
    )
    assert one(conn, "select count(*) from core.lobby_employments where org_id is null") == 0


def test_reports_link_to_bills_now_and_once_the_bills_are_stored(
    conn: Any, raw_store: DirStore
) -> None:
    numbers = named_bills()
    assert len(numbers) >= 5
    held_back = numbers[-1]
    seed_registrations(conn, raw_store)
    seed_bills(conn, numbers[:-1])
    run = load(conn, raw_store)
    assert run.counts["bill_links"] > 0
    linked = {
        r[0]
        for r in fetch(
            conn,
            "select b.base_number from core.lobby_bill_links l"
            " join core.bills b on b.id = l.bill_id",
        )
    }
    assert linked == set(numbers[:-1])
    for evidence, via in fetch(conn, "select evidence, via from core.lobby_bill_links"):
        assert via == "report"
        assert evidence["reports"] and all("/l2-report/" in e["url"] for e in evidence["reports"])
    assert (
        run.counts["bill_refs_in_stored_bienniums_linked"]
        < run.counts["bill_refs_in_stored_bienniums"]
    )
    # The held-back bill arrives later: the next daily run, a full relink, links it with no new
    # report (K-1041: the 10-minute runs relink only the reports they wrote).
    seed_bills(conn, [held_back])
    again = live.run_once(conn, Site(), raw_store, floor=record.FLOOR, page_size=SIZE, full=True)
    assert again.counts["bill_links_written"] >= 1
    assert (
        one(
            conn,
            "select count(*) from core.lobby_bill_links l join core.bills b on b.id = l.bill_id"
            " where b.base_number = %s",
            held_back,
        )
        >= 1
    )


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_the_crontab_runs_the_job_daily_and_the_check_every_10_minutes_under_one_lock() -> None:
    # K-1041 (decision 0911): the 10-minute check of the two fast datasets has its own line and
    # lock; it shares data.wa.gov with the daily run through the module's source lock.
    root = Path(__file__).resolve().parents[3]
    lines = [
        line
        for line in (root / "infra" / "cron" / "crontab").read_text().splitlines()
        if "kestrel_ingest.lobbying.live" in line and not line.startswith("#")
    ]
    assert len(lines) == 1
    minute, hour, dom, month, dow = lines[0].split()[:5]
    assert minute.isdigit() and hour.isdigit() and (dom, month, dow) == ("*", "*", "*")
    assert "flock -n /tmp/kestrel-pdc-lobbying.lock" in lines[0]
    polls = [
        line
        for line in (root / "infra" / "cron" / "crontab").read_text().splitlines()
        if "kestrel_ingest.lobby_poll pdc" in line and not line.startswith("#")
    ]
    assert len(polls) == 1 and polls[0].split()[0] == "5-55/10"
    assert "flock -n /tmp/kestrel-pdc-poll.lock" in polls[0]


class Spy:
    """A connection that keeps every statement its cursors run."""

    def __init__(self, inner: Any) -> None:
        self.inner, self.statements = inner, []

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def cursor(self) -> Any:
        spy, real = self, self.inner.cursor()

        class Cursor:
            def __getattr__(self, name: str) -> Any:
                return getattr(real, name)

            def execute(self, sql: str, *args: Any) -> Any:
                spy.statements.append(sql)
                return real.execute(sql, *args)

        return Cursor()


# What only an alert needs (K-944): the event call, and the lookups made to fill it.
EVENT_WORK = ("record_follow_event", "select distinct al.lobbyist_id", "and period_start <> %s")


def test_a_first_load_does_no_event_work(conn: Any, raw_store: DirStore) -> None:
    seed_registrations(conn, raw_store)
    spy = Spy(conn)
    run = load(spy, raw_store)
    assert run.kind == "backfill" and run.counts["report_rows_added"] > 0
    assert not [s for s in spy.statements if any(w in s for w in EVENT_WORK)]
