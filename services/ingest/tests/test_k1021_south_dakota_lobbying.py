"""State lobbying for South Dakota (K-1021, decision 0889), from recorded fixtures only (AGENTS.md
rule 14): `python -m kestrel_ingest.lobbying.states.record` with --sd 2025 --sd 2026."""

from __future__ import annotations

import io
import json
import re
import uuid
import zipfile
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying.states import base, live, south_dakota
from test_k07_live_db import DB, HOST, admin_sql
from test_k959_state_lobbying import add_session, one, query
from test_k1005_state_lobbying import ERROR_PAGE, Site

from scripts.testing import scratch_db as scratch_dbs

TODAY = date(2026, 12, 23)
SD = south_dakota.SouthDakota().jurisdiction


class Posts(Site):
    """The recorded pages, with the export posted as the source takes it."""

    def post(self, url: str, body: bytes, content_type: str) -> Response:
        sent = parse_qs(body.decode())
        assert url == south_dakota.SEARCH and sent["__VIEWSTATE"]
        key = south_dakota.export_url(int(sent[f"{south_dakota.PREFIX}slctYears"][0]))
        self.asked.append(key)
        return Response(url, 200, "application/octet-stream", self.pages[key])


def site() -> Posts:
    return Posts("sd")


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
        ensure_state(c, "sd")
        add_session(c, SD, "2025", "regular", date(2025, 1, 14))
        add_session(c, SD, "2026", "regular", date(2026, 1, 13))
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> DirStore:
    return DirStore(tmp_path / "raw")


def run(conn: Any, store: DirStore, at: Posts) -> Any:
    return base.run_state(conn, at, store, south_dakota.SouthDakota(), TODAY)


def load(conn: Any, store: DirStore, at: Posts | None = None) -> Any:
    got = run(conn, store, at or site())
    assert not got.errors, got.errors
    return got


def stored(conn: Any) -> list[list[Any]]:
    return query(
        conn,
        "select source_key, content_hash, changed_at, removed_at from core.lobby_reports"
        " where jurisdiction_id = %s order by source_key",
        SD,
    )


def refused(conn: Any, store: DirStore, at: Posts, words: str) -> None:
    before = stored(conn)
    got = run(conn, store, at)
    assert got.errors and all(words in e["message"] for e in got.errors), got.errors
    assert stored(conn) == before


def edited(change: Callable[[list[list[str]]], list[list[str]]], year: int = 2026) -> Posts:
    """The site with one year's export changed: `change` of its rows of cells."""
    at = site()
    key = south_dakota.export_url(year)
    text = south_dakota.text_of(at.pages[key], key)
    table = change([line.split("|") for line in text[:-2].split("\r\n")])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("LOBBYIST_REGISTRATION.txt", "".join("|".join(r) + "\r\n" for r in table))
    at.pages[key] = out.getvalue()
    return at


def test_south_dakota_is_registered() -> None:
    assert live.STATES["sd"] is south_dakota.SouthDakota


def test_a_row_per_authorized_registration_with_no_amount(conn: Any, store: DirStore) -> None:
    got = load(conn, store)
    assert query(
        conn,
        "select extract(year from period_start)::int, count(*), count(compensation),"
        " count(expenses), count(compensation_low) from core.lobby_reports group by 1 order by 1",
    ) == [[2025, 17, 0, 0, 0], [2026, 11, 0, 0, 0]]
    assert got.counts["registrations_pending"] == 2
    assert query(
        conn,
        "select client_name_raw, period_start, period_end, positions = '[]', source_url"
        " from core.lobby_reports where source_key = 'sd:2026:109562'",
    ) == [
        ["South Dakota Nurses Association", date(2026, 1, 1), date(2026, 12, 31), True,
         south_dakota.SEARCH],
    ]  # fmt: skip


def test_a_second_run_writes_only_its_run_log(conn: Any, store: DirStore) -> None:
    load(conn, store)
    before, cursor = stored(conn), query(conn, "select cursor from ingest.cursors")
    load(conn, store, edited(lambda table: table))  # the same rows in a zip made again
    assert stored(conn) == before and query(conn, "select cursor from ingest.cursors") == cursor


def test_nothing_stored_holds_a_contact_and_no_event_is_written(conn: Any, store: DirStore) -> None:
    load(conn, store)
    text = json.dumps(query(conn, "select to_jsonb(r) from core.lobby_reports r"), default=str)
    assert "REDACTED" not in text and "@" not in text
    assert not re.search(r"\b\d{10}\b", text)
    assert one(conn, "select count(*) from core.bill_events") == 0


def test_a_moved_column_is_read_by_name(conn: Any, store: DirStore) -> None:
    load(conn, store)
    before = stored(conn)
    load(conn, store, edited(lambda table: [row[::-1] for row in table]))
    assert stored(conn) == before
    refused(
        conn,
        store,
        edited(lambda table: [["ORG" if c == "EMPLOYER" else c for c in table[0]], *table[1:]]),
        "no column EMPLOYER",
    )


def test_an_error_page_and_a_cut_export_are_refused(conn: Any, store: DirStore) -> None:
    load(conn, store)
    for change in (lambda _: ERROR_PAGE, lambda body: body[: len(body) * 2 // 3]):
        at = site()
        at.edit("export=2026", change)
        refused(conn, store, at, "not a whole export")
    at = site()
    at.pages[south_dakota.SEARCH] = ERROR_PAGE
    refused(conn, store, at, "not the lobbyist search page")


def test_a_line_that_cannot_be_read_and_a_short_list_keep_the_rows(
    conn: Any, store: DirStore
) -> None:
    load(conn, store)
    refused(conn, store, edited(lambda t: [t[0], t[1][:-1], *t[2:]]), "cannot be read")
    refused(conn, store, edited(lambda t: t[:4]), "may be cut")
    refused(conn, store, edited(lambda t: [t[0], ["1999", *t[1][1:]], *t[2:]]), "a row of")


@pytest.mark.parametrize("status", [401, 403, 429])
def test_a_refusal_ends_the_run_at_once(conn: Any, store: DirStore, status: int) -> None:
    class Refuses(Posts):
        def post(self, url: str, body: bytes, content_type: str) -> Response:
            super().post(url, body, content_type)
            return Response(url, status, "text/html", b"no")

    at = Refuses("sd")
    got = run(conn, store, at)
    assert got.errors and len(at.asked) == 2  # the form, and one export


# --- a registration that is gone (decision 0908) --------------------------------------------------

T0 = datetime(2026, 12, 23, 18, tzinfo=UTC)


def later(conn: Any, store: DirStore, at: Posts, hours: float) -> Any:
    now = T0 + timedelta(hours=hours)
    got = base.run_state(conn, at, store, south_dakota.SouthDakota(), TODAY, now=now)
    assert not got.errors, got.errors
    return got


def without(number: str, *, renamed: bool = False) -> Posts:
    """The site without one registration, and with another's employer changed when `renamed`."""

    def change(table: list[list[str]]) -> list[list[str]]:
        head = table[0]
        at, employer = head.index("REGISTRATION_NUMBER"), head.index("EMPLOYER")
        left = [r for r in table if r[at] != number]
        assert len(left) == len(table) - 1
        status = head.index("REGISTRATION_STATUS")
        if renamed:
            row = next(r for r in left[1:] if r[status] == "Active")
            row[employer] = "Another Employer"
        return left

    return edited(change)


def is_live(conn: Any, key: str) -> bool:
    return bool(
        one(conn, "select removed_at is null from core.lobby_reports where source_key = %s", key)
    )


def test_a_registration_goes_after_the_second_read(conn: Any, store: DirStore) -> None:
    load(conn, store)
    before = stored(conn)
    got = later(conn, store, without("109562"), 0)
    assert got.counts["reports_missed"] == 1 and stored(conn) == before
    cursor = query(conn, "select cursor, xmin::text from ingest.cursors")
    later(conn, store, without("109562"), 19)
    assert stored(conn) == before
    assert query(conn, "select cursor, xmin::text from ingest.cursors") == cursor
    got = later(conn, store, without("109562"), 20)  # the same export is a second read
    assert got.counts["reports_removed"] == 1 and not is_live(conn, "sd:2026:109562")


def test_a_registration_that_is_back_stays(conn: Any, store: DirStore) -> None:
    load(conn, store)
    before = stored(conn)
    later(conn, store, without("109562"), 0)
    assert later(conn, store, site(), 20).counts["reports_back"] == 1
    assert later(conn, store, without("109562"), 40).counts["reports_missed"] == 1
    assert stored(conn) == before


def test_another_registration_changed_takes_none_away(conn: Any, store: DirStore) -> None:
    assert not hasattr(south_dakota.SouthDakota(), "filing")
    load(conn, store)
    got = later(conn, store, without("109562", renamed=True), 0)
    assert got.counts["reports_changed"] == got.counts["reports_missed"] == 1
    assert not got.counts["reports_removed"] and is_live(conn, "sd:2026:109562")


# --- two people of one name ---------------------------------------------------------------------


def person(number: int, employer: str, email: str, phone: str, zipcode: str) -> dict[str, str]:
    return {
        "REGISTRATION_NUMBER": str(number),
        "REGISTRATION_STATUS": "Active",
        "LOBBYIST_FIRST_NAME": "John",
        "LOBBYIST_MIDDLE_NAME": "Michael",
        "LOBBYIST_LAST_NAME": "Smith",
        "LOBBYIST_EMAIL": email,
        "LOBBYIST_PHONE": phone,
        "LOBBYIST_ZIP": zipcode,
        "EMPLOYER": employer,
    }


ONE = person(1, "Acme", "a@x.example", "(605) 555-0100", "57501")
SAME = person(2, "Best", "other@x.example", "605-555-0100", "57101")  # the phone ties them
OTHER = person(3, "Corn", "b@y.example", "605-555-0199", "57701")


def test_namesakes_are_kept_apart_and_one_person_is_not_split() -> None:
    who = south_dakota.filers([ONE, SAME, OTHER], south_dakota.Known({}, {}))
    assert who["1"] == who["2"] and who["3"] == f"{who['1']}-3"
    for sign in ("555-01", "example", "@"):
        assert sign not in "".join(who.values())


def test_a_namesake_keeps_the_id_in_another_year() -> None:
    who = south_dakota.filers([ONE, OTHER], south_dakota.Known({}, {}))
    known = south_dakota.Known(
        who, {"john michael smith": {who["1"]: {"acme"}, who["3"]: {"corn"}}}
    )
    later = {**OTHER, "REGISTRATION_NUMBER": "9", "LOBBYIST_ZIP": "57702"}
    assert south_dakota.filers([later], known) == {"9": who["3"]}
    # The same year read again, with the first one gone: nobody takes that one's id.
    assert south_dakota.filers([OTHER], known) == {"3": who["3"]}


def test_namesakes_are_two_lobbyists_with_one_name_shown(conn: Any, store: DirStore) -> None:
    def add(table: list[list[str]]) -> list[list[str]]:
        head, model = table[0], table[1]
        for new in (ONE, OTHER):
            row = dict(zip(head, model, strict=True)) | new
            row["REGISTRATION_NUMBER"] = f"90000{new['REGISTRATION_NUMBER']}"
            table.append([row[h] for h in head])
        return table

    load(conn, store, edited(add))
    rows = query(
        conn,
        "select lobbyist_name, filer_key, client_name_raw from core.lobby_reports"
        " where lobbyist_name = 'John Michael Smith' order by source_key",
    )
    assert [r[0] for r in rows] == ["John Michael Smith"] * 2 and rows[0][1] != rows[1][1]
    text = json.dumps(query(conn, "select to_jsonb(r) from core.lobby_reports r"), default=str)
    assert "555-01" not in text and "example" not in text
