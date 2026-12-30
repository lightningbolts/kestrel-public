"""State lobbying for Connecticut (K-1060, decision 0925), from recorded fixtures only (AGENTS.md
rule 14). The fixtures are the three answers the loader asks for, cut to 37 of the 782 rows, and
the description cut to the fields the loader reads, with its columns' names."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying import rollups
from kestrel_ingest.lobbying.states import base, connecticut, live
from test_k07_live_db import DB, HOST, admin_sql
from test_k959_state_lobbying import add_session, one, query
from test_k1005_state_lobbying import ERROR_PAGE, Site
from test_k1021_south_dakota_lobbying import site as south_dakota_site

from scripts.testing import scratch_db as scratch_dbs

TODAY = date(2026, 12, 23)
CT = connecticut.Connecticut().jurisdiction
ABOUT, TOTAL, PAGE = "/api/views/", "select=count", "group="


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    owner = pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")
    owner.cursor().execute(
        "truncate core.lobby_reports, core.lobby_bill_links, core.lobby_sources,"
        " core.lobby_org_periods, core.lobby_filer_periods, core.lobby_jurisdiction_periods cascade"
    )
    owner.commit()
    owner.close()
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_state(c, "ct")
        add_session(c, CT, "2025", "regular", date(2025, 1, 8))
        add_session(c, CT, "2026", "regular", date(2026, 2, 4))
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def site() -> Site:
    """The count and the page are two URLs of one path; `url` finds each by a part of its query."""
    return Site("ct")


def rows_url(at: Site, total: bool = False) -> str:
    [found] = [u for u in at.pages if "/resource/" in u and ("group=" in u) is not total]
    return found


def changed(
    change: Callable[[list[dict[str, str]]], list[dict[str, str]]], *, updated: int = 1
) -> Site:
    """The site with the dataset rewritten: its rows, its count and its update time."""
    at = site()
    url = rows_url(at)
    rows = change(json.loads(at.pages[url]))
    at.pages[url] = json.dumps(rows).encode()
    total = sum(int(r["source_rows"]) for r in rows)
    at.pages[rows_url(at, total=True)] = json.dumps([{"source_rows": str(total)}]).encode()
    stamp = json.loads(at.pages[connecticut.ABOUT])["rowsUpdatedAt"] + updated
    at.edit(ABOUT, lambda body: _meta(body, rowsUpdatedAt=stamp))
    return at


def _meta(body: bytes, **fields: Any) -> bytes:
    return json.dumps({**json.loads(body), **fields}).encode()


def run(conn: Any, store: DirStore, at: Site, **kwargs: Any) -> Any:
    return base.run_state(conn, at, store, connecticut.Connecticut(), TODAY, **kwargs)


def load(conn: Any, store: DirStore, at: Site | None = None, **kwargs: Any) -> Any:
    got = run(conn, store, at or site(), **kwargs)
    assert not got.errors, got.errors
    return got


def stored(conn: Any) -> list[list[Any]]:
    return query(
        conn,
        "select source_key, content_hash, changed_at, removed_at from core.lobby_reports"
        " where jurisdiction_id = %s order by source_key",
        CT,
    )


def refused(conn: Any, store: DirStore, at: Site, words: str) -> None:
    before = stored(conn)
    got = run(conn, store, at)
    assert got.errors and all(words in e["message"] for e in got.errors), got.errors
    assert stored(conn) == before


def of(conn: Any, name: str) -> list[list[Any]]:
    return query(
        conn,
        "select client_name_raw, filer_state_id, period_start, period_end from core.lobby_reports"
        " where lobbyist_name = %s and removed_at is null order by 1",
        name,
    )


def test_connecticut_is_registered() -> None:
    assert live.STATES["ct"] is connecticut.Connecticut


def test_a_row_per_in_house_registration_with_no_amount(conn: Any, store: DirStore) -> None:
    got = load(conn, store)
    # 32 in-house rows, all of 2025; a firm's member names no client. The dataset was written in
    # 2025, so it says nothing of 2026.
    assert query(
        conn,
        "select extract(year from period_start)::int, count(*), count(compensation),"
        " count(expenses), count(compensation_low), sum(jsonb_array_length(positions))::int"
        " from core.lobby_reports group by 1",
    ) == [[2025, 32, 0, 0, 0, 0]]
    assert got.counts["firm_members_unnamed"] == 5
    assert of(conn, "James Albis") == []  # "Graff Public Solutions, LLC" is a firm, not a client
    assert [r[0] for r in of(conn, "Carl Schiessl")] == ["CT Hospital Association"]
    assert of(conn, "Carl Schiessl")[0][2:] == [date(2025, 1, 1), date(2025, 4, 23)]
    assert of(conn, "Bruce Adams")[0][2:] == [date(2025, 1, 1), date(2025, 12, 31)]
    assert [r[0] for r in of(conn, "Lori Brown")] == ["CT League of Conservation Voters"]


def test_a_lobbyist_is_one_name_at_one_organization(conn: Any, store: DirStore) -> None:
    load(conn, store)
    assert len({r[1] for r in of(conn, "Jay Williams")}) == 2
    assert len({r[1] for r in of(conn, "Debbie Osborn")}) == 2  # her two employers are two filers


def test_an_id_never_depends_on_who_else_is_listed(conn: Any, store: DirStore) -> None:
    load(conn, store)
    ids = {r[0]: r[1] for r in of(conn, "Jay Williams")}
    hartford = "Hartford Foundation for Public Giving"
    load(conn, store, changed(without("RTX Corporation")))
    assert {r[0]: r[1] for r in of(conn, "Jay Williams")}[hartford] == ids[hartford]


def without(organization: str) -> Callable[[list[dict[str, str]]], list[dict[str, str]]]:
    return lambda rows: [r for r in rows if r["organization_name"] != organization]


def test_nothing_stored_holds_a_contact_and_no_event_is_written(conn: Any, store: DirStore) -> None:
    at = site()
    load(conn, store, at)
    assert not [u for u in at.asked if re.search("address|email|phone", u)]
    text = json.dumps(query(conn, "select to_jsonb(r) from core.lobby_reports r"), default=str)
    assert "@" not in text and not [u for u in at.asked if "zip" in u]
    assert one(conn, "select count(*) from core.bill_events") == 0


def test_an_unchanged_dataset_costs_one_request_and_writes_no_row(
    conn: Any, store: DirStore
) -> None:
    load(conn, store)
    before, cursor = stored(conn), query(conn, "select cursor from ingest.cursors")
    at = site()
    got = load(conn, store, at)
    assert at.asked == [connecticut.ABOUT] and got.counts["slices_unchanged"] == 2
    assert stored(conn) == before and query(conn, "select cursor from ingest.cursors") == cursor
    # The same rows under a new update time are read, and write nothing either.
    load(conn, store, changed(lambda rows: rows))
    assert stored(conn) == before


def test_a_moved_column_is_read_by_name(conn: Any, store: DirStore) -> None:
    load(conn, store)
    before = stored(conn)
    load(conn, store, changed(lambda rows: [dict(reversed(list(r.items()))) for r in rows]))
    assert stored(conn) == before
    # A row with a column that was not asked for is no answer to the question.
    refused(conn, store, renamed("status", "registration_status"), "not asked for")


@pytest.mark.parametrize(
    "column",
    ["first_name", "last_name", "organization_name", "member_type_type", "register_date", "status"],
)
def test_a_column_the_description_no_longer_has_refuses_the_read(
    conn: Any, store: DirStore, column: str
) -> None:
    load(conn, store)
    # As the portal answers for a column gone: no row holds it, which for `status` reads as active.
    at = changed(lambda rows: [{k: v for k, v in r.items() if k != column} for r in rows])
    at.edit(ABOUT, lambda body: _without(body, column))
    refused(conn, store, at, f"no column {column}")


def _without(body: bytes, column: str) -> bytes:
    columns = json.loads(body)["columns"]
    return _meta(body, columns=[c for c in columns if c["fieldName"] != column])


def ahn(**fields: str) -> Callable[[list[dict[str, str]]], list[dict[str, str]]]:
    return lambda rows: [{**r, **fields} if r["last_name"] == "Ahn" else r for r in rows]


@pytest.mark.parametrize(
    "fields",
    [
        {"status": "Inactive"},
        {"status": "Terminated: soon"},
        {"register_date": ""},
        {"member_type_type": "Volunteer"},
        {"organization_name": ""},
        {"first_name": "", "last_name": "Ahn"},
    ],
)
def test_a_row_that_cannot_be_read_keeps_its_stored_row(
    conn: Any, store: DirStore, fields: dict[str, str]
) -> None:
    then = datetime(2026, 12, 23, tzinfo=UTC)
    load(conn, store, now=then)
    before = stored(conn)
    at = changed(ahn(**fields))
    got = load(conn, store, at, now=then + timedelta(days=1))
    assert got.counts["lines_unread"] == 1 and got.counts["reports_missed"] == 0
    got = load(conn, store, at, now=then + timedelta(days=2))  # unchanged: confirms nothing
    assert got.counts["reports_removed"] == 0 and stored(conn) == before


def test_an_unreadable_row_leaves_an_earlier_miss_unconfirmed(conn: Any, store: DirStore) -> None:
    then = datetime(2026, 12, 23, tzinfo=UTC)
    load(conn, store, now=then)
    gone = changed(lambda rows: [r for r in rows if r["last_name"] != "Ahn"])
    load(conn, store, gone, now=then + timedelta(days=1))
    at = changed(ahn(status="Inactive"), updated=2)  # back, and unreadable
    for day in (3, 4):
        assert load(conn, store, at, now=then + timedelta(days=day)).counts["reports_removed"] == 0
    assert of(conn, "Jean Ahn")


def renamed(old: str, new: str) -> Site:
    return changed(
        lambda rows: [{new if k == old else k: v for k, v in r.items()} for r in rows], updated=2
    )


def test_a_cut_answer_and_an_error_page_are_refused(conn: Any, store: DirStore) -> None:
    load(conn, store)
    at = changed(lambda rows: rows)
    at.pages[rows_url(at)] = at.pages[rows_url(at)][:500]
    refused(conn, store, at, "Unterminated string")
    at = changed(lambda rows: rows)
    at.pages[rows_url(at)] = json.dumps(json.loads(at.pages[rows_url(at)])[:30]).encode()
    refused(conn, store, at, "do not add up")
    at = changed(lambda rows: rows)
    at.pages[rows_url(at)] = ERROR_PAGE
    refused(conn, store, at, "Expecting value")
    at = site()
    at.pages[connecticut.ABOUT] = ERROR_PAGE
    refused(conn, store, at, "not the dataset's description")


def test_a_short_list_another_licence_and_a_row_of_another_period_are_refused(
    conn: Any, store: DirStore
) -> None:
    load(conn, store)
    refused(conn, store, changed(lambda rows: rows[:25]), "may be cut")
    at = site()
    at.edit(ABOUT, lambda body: _meta(body, licenseId="SEE_TERMS"))
    refused(conn, store, at, "the licence is now")
    later = changed(
        lambda rows: [{**rows[0], "register_date": "2027-01-04T00:00:00.000"}, *rows[1:]]
    )
    refused(conn, store, later, "after its own period")


def test_the_second_year_opens_when_the_dataset_is_written_in_it(
    conn: Any, store: DirStore
) -> None:
    load(conn, store)
    at = changed(lambda rows: rows)
    march = int(datetime(2026, 3, 1, tzinfo=UTC).timestamp())
    at.edit(ABOUT, lambda b: _meta(b, rowsUpdatedAt=march))
    load(conn, store, at)
    # Everyone not terminated in 2025.
    assert query(
        conn,
        "select extract(year from period_start)::int, count(*) from core.lobby_reports"
        " group by 1 order by 1",
    ) == [[2025, 32], [2026, 29]]


def test_the_update_year_is_read_in_connecticut(conn: Any, store: DirStore) -> None:
    at = changed(lambda rows: rows)
    evening = int(datetime(2026, 1, 1, 1, tzinfo=UTC).timestamp())  # 8 p.m. on 31 December 2025
    at.edit(ABOUT, lambda b: _meta(b, rowsUpdatedAt=evening))
    load(conn, store, at)
    assert query(
        conn, "select distinct extract(year from period_start)::int from core.lobby_reports"
    ) == [[2025]]


def test_a_dataset_of_the_next_period_leaves_the_stored_years(conn: Any, store: DirStore) -> None:
    load(conn, store)
    before = stored(conn)
    at = changed(lambda rows: rows)
    at.edit(
        ABOUT,
        lambda b: _meta(
            b,
            name="Lobbyist Communicators 2027-2028",
            rowsUpdatedAt=int(datetime(2027, 2, 1, tzinfo=UTC).timestamp()),
        ),
    )
    got = load(conn, store, at)
    assert stored(conn) == before and got.counts["reports_missed"] == 0
    assert at.asked == [connecticut.ABOUT]


def test_a_row_that_is_gone_is_removed_by_the_second_read(conn: Any, store: DirStore) -> None:
    then = datetime(2026, 12, 23, tzinfo=UTC)
    load(conn, store, now=then)
    gone = changed(lambda rows: [r for r in rows if r["last_name"] != "Ahn"])
    assert load(conn, store, gone, now=then + timedelta(days=1)).counts["reports_missed"] == 1
    assert of(conn, "Jean Ahn")
    got = load(conn, store, gone, now=then + timedelta(days=2))  # the description alone
    assert got.counts["reports_removed"] == 1 and not of(conn, "Jean Ahn")


@pytest.mark.parametrize("status", [401, 403, 429])
def test_a_refusal_ends_the_run_at_once(conn: Any, store: DirStore, status: int) -> None:
    class Refuses(Site):
        def get(self, url: str, **kwargs: Any) -> Response:
            super().get(url, **kwargs)
            return Response(url, status, "text/html", b"no")

    at = Refuses("ct")
    got = run(conn, store, at)
    assert got.errors and at.asked == [connecticut.ABOUT]


SD = "ocd-jurisdiction/country:us/state:sd/government"


def seed_south_dakota(conn: Any, store: DirStore) -> None:
    ensure_state(conn, "sd")
    add_session(conn, SD, "2025", "regular", date(2025, 1, 14))
    add_session(conn, SD, "2026", "regular", date(2026, 1, 13))
    conn.commit()
    got = base.run_state(conn, south_dakota_site(), store, live.STATES["sd"](), TODAY)
    assert not got.errors, got.errors
    rollups.register(conn, SD, "sd-sos-lobby")
    conn.commit()
    rollups.refresh(conn, place=SD)
    conn.commit()


def others(conn: Any) -> list[list[list[Any]]]:
    """Every row of the lobbying tables that is not Connecticut's."""
    return [
        query(
            conn,
            f"select to_jsonb(t) from core.{table} t where jurisdiction_id <> %s"
            " order by to_jsonb(t)::text",
            CT,
        )
        for table in (
            "lobby_reports",
            "lobby_org_periods",
            "lobby_filer_periods",
            "lobby_jurisdiction_periods",
        )
    ]


def test_the_rollup_gives_connecticuts_totals_and_changes_no_other_places(
    conn: Any, store: DirStore
) -> None:
    seed_south_dakota(conn, store)
    before = others(conn)
    assert all(before), "another place's rows and rollups must be there to be compared"
    load(conn, store)
    rollups.register(conn, CT, "ct-ose-lobby")
    rollups.refresh(conn, place=CT)
    conn.commit()
    assert query(
        conn,
        "select extract(year from period_start)::int, reports, spend, bills"
        " from core.lobby_jurisdiction_periods where jurisdiction_id = %s",
        CT,
    ) == [[2025, 32, None, 0]]
    assert others(conn) == before
