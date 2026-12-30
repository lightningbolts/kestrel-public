"""K-1038 (decision 0908): a row is removed only after two complete reads, 20 hours apart, miss it.
On the recorded sources of K-959 and K-995 (AGENTS.md rule 14); the tests pass the time in."""

# ruff: noqa: F811 - the fixtures come from K-959's test file

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.lobbying import rollups
from kestrel_ingest.lobbying.states import base, maryland, nevada, ohio, texas
from kestrel_ingest.lobbying.states import california as ca
from test_k959_state_lobbying import (  # noqa: F401
    BILLS,
    INCOME,
    TX,
    DiesAfterOneBatch,
    Killed,
    Site,
    add_bill,
    add_session,
    co,
    conn,
    il,
    one,
    query,
    store,
    versions,
    workbook,
)
from test_k995_california_lobbying import Site as Zip
from test_k1005_state_lobbying import STATES as LATER
from test_k1005_state_lobbying import Site as Lists
from test_k1005_state_lobbying import as_csv, nv_edit, rows_of
from test_k1005_state_lobbying import conn as later  # noqa: F401

TODAY = date(2026, 12, 22)
T0 = datetime(2026, 12, 22, 6, tzinfo=UTC)
ILLINOIS = "9xbi-x7x8"
FRAZIER = "co:2025-2026:20235015284:02:"  # one lobbyist's February: one client, 47 bills
MERCER = "co:2025-2026:20145020590:08:"  # another's August: several clients
GOOGLE = "ca:2025q2:1265187:"  # two firms' rows and its own


def hours(n: float) -> datetime:
    return T0 + timedelta(hours=n)


def load(conn: Any, store: DirStore, state: Any, site: Any, at: float, **how: Any) -> Any:
    run = base.run_state(conn, site, store, state, TODAY, now=hours(at), **how)
    assert not run.errors, run.errors
    return run


def rows(conn: Any, prefix: str) -> dict[str, bool]:
    """The keys that start with this, and whether each is live."""
    return dict(
        query(
            conn, "select source_key, removed_at is null from core.lobby_reports"
            " where starts_with(source_key, %s) order by 1", prefix,
        )
    )  # type: ignore[arg-type]  # fmt: skip


def live(conn: Any, prefix: str) -> list[str]:
    return [key for key, there in rows(conn, prefix).items() if there]


def entry(conn: Any, state: Any, slice_id: str) -> dict[str, Any]:
    cursor = one(conn, "select cursor from ingest.cursors where adapter = %s", state.source)
    return dict(cursor["slices"][slice_id])


def cursor_version(conn: Any) -> Any:
    return query(conn, "select adapter, xmin::text from ingest.cursors order by 1")


def spend(conn: Any, prefix: str) -> Any:
    return one(
        conn, "select sum(coalesce(compensation, 0) + coalesce(expenses, 0)) from"
        " core.lobby_reports where starts_with(source_key, %s) and removed_at is null", prefix,
    )  # fmt: skip


def links(conn: Any) -> int:
    return int(one(conn, "select count(*) from core.lobby_bill_links"))


def without_frazier() -> Site:
    """Colorado, whole and consistent, but for one report."""

    def drop(found: list[dict[str, Any]]) -> None:
        found[:] = [r for r in found if (r["primarylobbyistid"], r["reportmonth"])
                    != ("20235015284", "February")]  # fmt: skip

    site = Site("co")
    site.edit(BILLS, "2025-2026", drop)
    site.edit(INCOME, "2025-2026", drop)
    return site


def raise_pay(site: Site, by: int = 1) -> Site:
    def change(found: list[dict[str, Any]]) -> None:
        for row in found:
            row["incomeamount"] = str(Decimal(row["incomeamount"]) + by)

    site.edit(INCOME, "2025-2026", change)
    return site


def california(conn: Any) -> ca.California:
    ensure_state(conn, "ca")
    jid = ca.California().jurisdiction
    add_session(conn, jid, "20232024", "regular", date(2024, 1, 3))
    add_session(conn, jid, "20252026", "regular", date(2024, 12, 2))
    conn.commit()
    return ca.California()


@pytest.fixture
def colorado(conn: Any, store: DirStore) -> str:
    """Colorado loaded, with a bill that only the February report names. Gives the report's key."""
    site = Site("co")
    named = json.loads(site.pages[site.urls(BILLS, "2025-2026")[1][-1]])
    written = next(
        r["billnumber"]
        for r in named
        if r["primarylobbyistid"] == "20235015284"
        and r["reportmonth"] == "February"
        and re.match(r"(HB|SB)26-\d+$", r["billnumber"])
    )
    add_bill(conn, co().jurisdiction, "2026A", written[:2], int(written.split("-")[1]))
    load(conn, store, co(), Site("co"), -24)
    (key,) = live(conn, FRAZIER)
    assert links(conn) > 0
    return key


# --- missing once, missing twice ----------------------------------------------------------------


def test_a_row_missing_once_stays_and_missing_twice_goes(
    conn: Any, store: DirStore, colorado: str
) -> None:  # fmt: skip
    jid = co().jurisdiction
    total = "select spend from core.lobby_jurisdiction_periods where jurisdiction_id = %s" \
        " and period_start = '2026-01-01'"  # fmt: skip
    rollups.register(conn, jid, co().source)
    rollups.refresh(conn)
    before, linked, stored = one(conn, total, jid), links(conn), versions(conn)

    run = load(conn, store, co(), without_frazier(), 0)
    assert run.counts["reports_missed"] == 1 and not run.counts["reports_removed"]
    assert versions(conn) == stored and links(conn) == linked
    rollups.refresh(conn)
    assert one(conn, total, jid) == before
    assert entry(conn, co(), "2025-2026")["missed"] == {"2026-12-22T06:00:00+00:00": [colorado]}

    # Other bytes, still without it: the second read.
    run = load(conn, store, co(), raise_pay(without_frazier(), 0), 20)
    assert run.counts["reports_removed"] == 1 and rows(conn, FRAZIER) == {colorado: False}
    assert run.counts["bill_links_dropped"] == linked and links(conn) == 0
    assert "missed" not in entry(conn, co(), "2025-2026")
    rollups.refresh(conn)
    assert one(conn, total, jid) == before - Decimal("943.75")


def test_other_bytes_are_a_second_read_only_after_the_wait(
    conn: Any, store: DirStore, colorado: str
) -> None:  # fmt: skip
    load(conn, store, co(), without_frazier(), 0)
    for n, at in enumerate((0.1, 19.9)):
        run = load(conn, store, co(), raise_pay(without_frazier(), n + 1), at)
        assert run.counts["reports_changed"] and not run.counts["reports_missed"]
        assert live(conn, FRAZIER) == [colorado]
    run = load(conn, store, co(), raise_pay(without_frazier(), 3), 20)
    assert run.counts["reports_removed"] == 1 and not live(conn, FRAZIER)


def test_a_row_that_is_back_loses_its_note(
    conn: Any, store: DirStore, colorado: str
) -> None:  # fmt: skip
    load(conn, store, co(), without_frazier(), 0)
    run = load(conn, store, co(), Site("co"), 5)
    assert run.counts["reports_back"] == 1 and "missed" not in entry(conn, co(), "2025-2026")
    run = load(conn, store, co(), without_frazier(), 21)
    assert run.counts["reports_missed"] == 1 and live(conn, FRAZIER) == [colorado]
    load(conn, store, co(), without_frazier(), 40)
    assert live(conn, FRAZIER) == [colorado]
    load(conn, store, co(), without_frazier(), 41)
    assert not live(conn, FRAZIER)


def test_a_refused_read_is_no_read(
    conn: Any, store: DirStore, colorado: str
) -> None:  # fmt: skip
    def torn(site: Site) -> Site:
        site.pages[site.urls(INCOME, "2025-2026")[0]] = b'[{"source_rows":"1","incomeamount":"1"}]'
        return site

    class Down(Site):
        def get(self, url: str, **how: Any) -> Response:
            return Response(url, 503, None, b"")

    def failed(site: Site, at: float) -> None:
        kept = cursor_version(conn), versions(conn)
        run = base.run_state(conn, site, store, co(), TODAY, now=hours(at))
        assert run.errors and (cursor_version(conn), versions(conn)) == kept

    failed(torn(without_frazier()), 0)  # it notes nothing
    load(conn, store, co(), without_frazier(), 21)
    failed(torn(without_frazier()), 42)  # it confirms nothing
    failed(Down("co"), 43)
    failed(torn(Site("co")), 44)  # and it clears nothing
    assert live(conn, FRAZIER) == [colorado]
    run = load(conn, store, co(), without_frazier(), 45)
    assert run.counts["reports_removed"] == 1


# --- a source that stays the same ----------------------------------------------------------------


def test_the_same_colorado_pages_confirm_a_loss(
    conn: Any, store: DirStore, colorado: str
) -> None:  # fmt: skip
    load(conn, store, co(), without_frazier(), 0)
    site = without_frazier()
    kept = cursor_version(conn), versions(conn)
    run = load(conn, store, co(), site, 19)
    assert run.counts["slices_unchanged"] == 2 and (cursor_version(conn), versions(conn)) == kept
    asked, site.asked = site.asked, []
    run = load(conn, store, co(), site, 20)
    assert run.counts["slices_unchanged"] == 2 and run.counts["reports_removed"] == 1
    assert site.asked == asked and not live(conn, FRAZIER) and links(conn) == 0
    kept = cursor_version(conn), versions(conn)
    load(conn, store, co(), site, 60)
    assert (cursor_version(conn), versions(conn)) == kept


def lost_texan(conn: Any, store: DirStore) -> tuple[Site, str]:
    load(conn, store, TX(), Site("tx"), -24)
    site = Site("tx")
    gone = texas.rows(site.pages[texas.file_url("2025")])[-1]["FilerID"]
    (key,) = live(conn, f"tx:2025:{gone}:")
    workbook(site, "2025", lambda found: found.pop())
    run = load(conn, store, TX(), site, 0)
    assert run.counts["reports_missed"] == 1 and live(conn, key) == [key]
    return site, key


def test_a_texas_file_answered_304_confirms_a_loss(conn: Any, store: DirStore) -> None:
    site, key = lost_texan(conn, store)
    site.asked = []
    count = "select count(*) from ingest.raw_objects"
    first = one(conn, count)
    kept = cursor_version(conn), versions(conn)
    load(conn, store, TX(), site, 19)
    assert (cursor_version(conn), versions(conn)) == kept
    asked, site.asked = site.asked, []
    raws = one(conn, count)
    before = entry(conn, TX(), "2025")
    run = load(conn, store, TX(), site, 20)
    assert run.counts["reports_removed"] == 1 and rows(conn, key) == {key: False}
    assert site.asked == asked
    # The code page and the 404 of a year without a file, as in any unchanged run.
    assert one(conn, count) - raws == raws - first == 2
    del before["missed"]
    assert entry(conn, TX(), "2025") == before  # so the next run is a 304 again


def test_a_file_that_is_missing_confirms_nothing(conn: Any, store: DirStore) -> None:
    site, key = lost_texan(conn, store)
    body = site.pages.pop(texas.file_url("2025"))
    load(conn, store, TX(), site, 30)  # 404
    assert live(conn, key) == [key]
    site.pages[texas.file_url("2025")] = body
    load(conn, store, TX(), site, 31)
    assert not live(conn, key)


def test_a_year_that_was_not_asked_for_confirms_nothing(conn: Any, store: DirStore) -> None:
    """A loader may give None for a year it did not ask about, after a 304 for another."""

    class Rests(TX):
        def read(self, slice_id: str, *args: Any) -> Any:
            return None if slice_id == "2025" else super().read(slice_id, *args)

        def slices(self, floor: int, today: date) -> list[str]:
            return ["2026", "2025"]

    site, key = lost_texan(conn, store)
    load(conn, store, Rests(), site, 30)
    assert live(conn, key) == [key]


def lost_quarter(conn: Any, store: DirStore) -> tuple[Any, Zip, list[str]]:
    """California without one organization's quarter."""
    state, site = california(conn), Zip()
    load(conn, store, state, site, -24)
    keys = live(conn, GOOGLE)
    assert len(keys) == 3
    site.edit(ca.COVERS, lambda found: _drop(found, "3070427"))
    run = load(conn, store, state, site, 0)
    assert run.counts["reports_missed"] == 3 and live(conn, GOOGLE) == keys
    return state, site, keys


def _drop(found: list[dict[str, str]], filing: str) -> None:
    found[:] = [r for r in found if r["FILING_ID"] != filing]


def test_an_unchanged_california_file_confirms_a_loss(conn: Any, store: DirStore) -> None:
    state, site, keys = lost_quarter(conn, store)
    site.asked.clear()
    kept = cursor_version(conn), versions(conn)
    load(conn, store, state, site, 19)
    assert (cursor_version(conn), versions(conn)) == kept
    run = load(conn, store, state, site, 20)
    assert run.counts["reports_removed"] == 3 and not live(conn, GOOGLE)
    assert site.asked == [f"-{ca.TAIL}"] * 2  # 304 both times
    site.asked.clear()
    load(conn, store, state, site, 21)
    assert site.asked == [f"-{ca.TAIL}"]


def test_a_new_california_file_of_the_same_members_confirms_a_loss(
    conn: Any, store: DirStore
) -> None:  # fmt: skip
    state, site, _ = lost_quarter(conn, store)
    site.publish()
    site.asked.clear()
    run = load(conn, store, state, site, 20)
    assert run.counts["reports_removed"] == 3 and len(site.asked) == 1


def test_a_row_held_back_keeps_its_note_as_it_was(conn: Any, store: DirStore) -> None:
    state, site, keys = lost_quarter(conn, store)
    without = site.tables[ca.COVERS][1]
    # The report is there again and cannot be read: its rows are held back.
    broken = {**next(r for r in Zip().tables[ca.COVERS][1] if r["FILING_ID"] == "3070427")}
    broken["RCPCMTE_ID"] = None  # type: ignore[assignment]
    site.edit(ca.COVERS, lambda found: found.append(broken))
    run = load(conn, store, state, site, 21)
    assert run.counts["reports_kept"] == 3 and not run.counts["reports_removed"]
    assert entry(conn, state, "2025")["held"] == {"2026-12-22T06:00:00+00:00": keys}
    load(conn, store, state, site, 45)  # the same file: still no word of them
    assert live(conn, GOOGLE) == keys
    # Gone again from a file that can be read: the note is the first one.
    site.tables[ca.COVERS] = (site.tables[ca.COVERS][0], [r for r in without if r is not broken])
    site.publish()
    run = load(conn, store, state, site, 46)
    assert run.counts["reports_removed"] == 3 and not live(conn, GOOGLE)


def test_an_illinois_registration_goes_after_the_second_read(conn: Any, store: DirStore) -> None:
    load(conn, store, il(), Site("il"), -24)
    site = Site("il")
    site.edit(ILLINOIS, "2025", lambda found: _drop_client(found, "6370"))
    for at in (0, 19):
        load(conn, store, il(), site, at)
        assert live(conn, "il:2025:9225:") == ["il:2025:9225:3608", "il:2025:9225:6370"]
    load(conn, store, il(), site, 20)
    assert live(conn, "il:2025:9225:") == ["il:2025:9225:3608"]


def _drop_client(found: list[dict[str, Any]], client: str) -> None:
    found[:] = [r for r in found if r["client_id"] != client]


def test_a_loss_a_person_accepts_goes_at_once(conn: Any, store: DirStore) -> None:
    site, key = lost_texan(conn, store)
    run = load(conn, store, TX(), site, 1, allow_loss=True)  # the file answers 304
    assert run.counts["reports_removed"] == 1 and not live(conn, key)


def test_noted_rows_count_against_the_third(conn: Any, store: DirStore) -> None:
    """A year that loses a little with every read is refused as one that loses it all at once."""
    load(conn, store, TX(), Site("tx"), -24)
    stored = live(conn, "tx:2025:")
    site = Site("tx")
    workbook(site, "2025", lambda found: found.__delitem__(slice(-7, None)))
    run = load(conn, store, TX(), site, 0)
    noted = run.counts["reports_missed"]
    assert 0 < noted * 3 <= len(stored) < (noted + 2) * 3
    workbook(site, "2025", lambda found: found.__delitem__(slice(-2, None)))
    site.stamps[texas.file_url("2025")] = "Thu, 24 Dec 2026 20:35:11 GMT"
    run = base.run_state(conn, site, store, TX(), TODAY, now=hours(21))
    assert "more than a third" in run.errors[0]["message"]
    assert f"{noted + 2} of {len(stored)}" in run.errors[0]["message"]
    assert live(conn, "tx:2025:") == stored


# --- an amended report ----------------------------------------------------------------------------


def test_the_filing_of_each_states_key() -> None:
    assert co().filing("co:2025-2026:20235015284:02:0a1b") == "co:2025-2026:20235015284:02"
    assert il().filing("il:2025:9225:6370") == "il:2025:9225"
    assert ca.California().filing("ca:2025q2:1265187:own") == "ca:2025q2:1265187"
    assert TX().filing("tx:2025:64060:0a1b:2025-02-10") == "tx:2025:64060"
    assert nevada.Nevada().filing("nv:2025:r:0a1b:2c3d") == "nv:2025:r:0a1b"
    assert nevada.Nevada().filing("nv:2025:x:83rd2025:0a1b") == "nv:2025:x:83rd2025:0a1b"
    assert base.filing("md:2025:r:R025185") == "md:2025:r:R025185"  # a state that does not say
    assert not hasattr(ohio.Ohio(), "filing") and not hasattr(maryland.Maryland(), "filing")


def test_a_colorado_client_retyped_replaces_its_row(
    conn: Any, store: DirStore, colorado: str
) -> None:
    before, total = live(conn, MERCER), spend(conn, "co:")
    site = Site("co")

    def retype(found: list[dict[str, Any]]) -> None:
        for row in found:
            if row["reportmonth"] == "August" and row["clientname"].startswith("Brownstein"):
                row["clientname"] = "Brownstein Hyatt"

    site.edit(INCOME, "2025-2026", retype)
    run = load(conn, store, co(), site, 0)
    assert run.counts["reports_added"] == run.counts["reports_removed"] == 1
    assert not run.counts["reports_missed"]
    after = live(conn, MERCER)
    assert len(after) == len(before) and len(set(after) - set(before)) == 1
    assert spend(conn, "co:") == total


def test_an_illinois_client_with_another_id_replaces_its_row(conn: Any, store: DirStore) -> None:
    load(conn, store, il(), Site("il"), -24)
    site = Site("il")
    site.edit(ILLINOIS, "2025", lambda found: found[-1].update(client_id="99999"))
    entity = json.loads(site.pages[site.urls(ILLINOIS, "2025")[1][0]])[-1]["ent_id"]
    before = live(conn, f"il:2025:{entity}:")
    load(conn, store, il(), site, 0)
    after = live(conn, f"il:2025:{entity}:")
    assert len(after) == len(before) and after != before


@pytest.mark.parametrize("retyped", [{"Start": "03/03/2025"}, {"Client Name": "Another Name LLC"}])
def test_a_texas_line_retyped_replaces_its_row(
    conn: Any, store: DirStore, retyped: dict[str, str]
) -> None:  # fmt: skip
    load(conn, store, TX(), Site("tx"), -24)
    site = Site("tx")
    filer = texas.rows(site.pages[texas.file_url("2025")])[0]["FilerID"]
    (before,) = live(conn, f"tx:2025:{filer}:")
    workbook(site, "2025", lambda found: found[0].update(retyped))
    load(conn, store, TX(), site, 0)
    (after,) = live(conn, f"tx:2025:{filer}:")
    assert after != before


@pytest.mark.parametrize("change", ["firm-renamed", "firm-to-own"])
def test_a_california_amendment_replaces_its_rows(conn: Any, store: DirStore, change: str) -> None:
    state, site = california(conn), Zip()
    load(conn, store, state, site, -24)
    before, total = live(conn, GOOGLE), spend(conn, GOOGLE)
    (line,) = [r for r in site.tables[ca.PAYMENTS][1]
               if r["FILING_ID"] == "3070427" and "KP" in r["EMPLR_NAML"]]  # fmt: skip
    if change == "firm-renamed":
        line["EMPLR_NAML"] = "A FIRM NO REPORT NAMES"
    else:  # its pay was the organization's own lobbyists', line A, and never the firm's, line B
        paid = Decimal(line["PER_TOTAL"])
        site.tables[ca.PAYMENTS][1].remove(line)
        for r in site.tables[ca.SUMMARY][1]:
            if r["FILING_ID"] == "3070427" and r["LINE_ITEM"] in ("A", "B"):
                sign = 1 if r["LINE_ITEM"] == "A" else -1
                r["AMOUNT_A"] = str(Decimal(r["AMOUNT_A"] or 0) + sign * paid)
    site.publish()
    run = load(conn, store, state, site, 0)
    assert run.counts["reports_removed"] == 1 and not run.counts["reports_missed"]
    after = live(conn, GOOGLE)
    assert f"{GOOGLE}F00409" in before and f"{GOOGLE}F00409" not in after
    assert spend(conn, GOOGLE) == total


# --- stopped loads --------------------------------------------------------------------------------


def killed(conn: Any, store: DirStore, site: Site, at: float) -> None:
    with pytest.raises(Killed):
        base.run_state(DiesAfterOneBatch(conn), site, store, co(), TODAY, now=hours(at))


def is_whole(conn: Any, store: DirStore, site: Site) -> None:
    """The live rows are what the source gives, and nothing is left to do."""
    state = co()
    state.today = TODAY
    fetch = base.Fetcher(
        conn, base.Run(conn, state.source, "live", state.jurisdiction), site, store, state.source
    )
    want = {r.source_key: r.row("co")["hash"] for year in ("2023-2024", "2025-2026")
            for r in state.read(year, 2022, fetch, {}).build()}  # fmt: skip
    got = query(conn, "select source_key, encode(content_hash, 'hex') from core.lobby_reports"
                      " where removed_at is null")  # fmt: skip
    assert dict(got) == want  # type: ignore[arg-type]
    kept = cursor_version(conn), versions(conn)
    load(conn, store, co(), site, 99)
    assert (cursor_version(conn), versions(conn)) == kept


def test_a_stopped_load_keeps_the_notes_before_it(
    conn: Any, store: DirStore, colorado: str, monkeypatch: pytest.MonkeyPatch
) -> None:  # fmt: skip
    monkeypatch.setattr(base, "BATCH", 2)
    load(conn, store, co(), without_frazier(), 0)
    site = raise_pay(without_frazier())
    killed(conn, store, site, 20)
    assert live(conn, FRAZIER) == [colorado]
    left = entry(conn, co(), "2025-2026")
    assert "digest" not in left and list(left["missed"].values()) == [[colorado]]
    run = load(conn, store, co(), site, 21)
    assert run.counts["reports_removed"] == 1 and links(conn) == 0
    is_whole(conn, store, site)


def test_a_row_back_in_a_stopped_load_has_no_note_left(
    conn: Any, store: DirStore, colorado: str, monkeypatch: pytest.MonkeyPatch
) -> None:  # fmt: skip
    monkeypatch.setattr(base, "BATCH", 2)
    load(conn, store, co(), without_frazier(), 0)
    killed(conn, store, raise_pay(Site("co")), 5)
    site = raise_pay(without_frazier())
    load(conn, store, co(), site, 21)
    assert live(conn, FRAZIER) == [colorado]
    load(conn, store, co(), site, 41)
    is_whole(conn, store, site)


def test_a_row_back_in_a_load_stopped_before_the_end_has_no_note_left(
    conn: Any, store: DirStore, colorado: str, monkeypatch: pytest.MonkeyPatch
) -> None:  # fmt: skip
    """Nothing but the note changed, so no batch was written."""
    load(conn, store, co(), without_frazier(), 0)
    with monkeypatch.context() as patch:
        patch.setattr(base, "link_bills", lambda *_: (_ for _ in ()).throw(Killed()))
        with pytest.raises(Killed):
            base.run_state(conn, Site("co"), store, co(), TODAY, now=hours(5))
    load(conn, store, co(), without_frazier(), 21)
    assert live(conn, FRAZIER) == [colorado]


def test_a_stopped_load_never_leaves_a_report_and_its_amendment(
    conn: Any, store: DirStore, colorado: str, monkeypatch: pytest.MonkeyPatch
) -> None:  # fmt: skip
    monkeypatch.setattr(base, "BATCH", 1)
    site = Site("co")

    def retype(found: list[dict[str, Any]]) -> None:
        for row in found:
            if row["primarylobbyistid"] == "20235015284" and row["reportmonth"] == "February":
                row["clientname"] = "Colorado Hospitals"

    site.edit(BILLS, "2025-2026", retype)
    site.edit(INCOME, "2025-2026", retype)
    killed(conn, store, site, 0)
    (new,) = live(conn, FRAZIER)
    assert new != colorado
    load(conn, store, co(), site, 1)
    assert live(conn, FRAZIER) == [new]
    is_whole(conn, store, site)


def test_the_notes_of_a_stopped_load_remove_nothing(
    conn: Any, store: DirStore, colorado: str, monkeypatch: pytest.MonkeyPatch
) -> None:  # fmt: skip
    monkeypatch.setattr(base, "BATCH", 2)
    site = raise_pay(without_frazier())
    killed(conn, store, site, 0)
    run = load(conn, store, co(), site, 21)
    assert run.counts["reports_missed"] == 1 and live(conn, FRAZIER) == [colorado]
    load(conn, store, co(), site, 41)
    is_whole(conn, store, site)


def test_a_removal_stopped_on_an_unchanged_source_is_done_next_time(
    conn: Any, store: DirStore, colorado: str, monkeypatch: pytest.MonkeyPatch
) -> None:  # fmt: skip
    site = without_frazier()
    load(conn, store, co(), site, 0)
    for name in ("remove", "link_bills"):  # before the row is written, and after
        with monkeypatch.context() as patch:
            patch.setattr(base, name, lambda *_: (_ for _ in ()).throw(Killed()))
            with pytest.raises(Killed):
                base.run_state(conn, site, store, co(), TODAY, now=hours(20))
    assert not live(conn, FRAZIER) and links(conn) > 0
    load(conn, store, co(), site, 21)
    assert links(conn) == 0
    is_whole(conn, store, site)


def test_a_stopped_transfer_between_two_rows_counts_once(
    conn: Any, store: DirStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two firms' amounts trade places. One of the two rows alone would give a wrong total."""
    monkeypatch.setattr(base, "BATCH", 1)
    state, site = california(conn), Zip()
    load(conn, store, state, site, -24)
    total, before = spend(conn, GOOGLE), money(conn)
    one_, other = [
        r
        for r in site.tables[ca.PAYMENTS][1]
        if r["FILING_ID"] == "3070427" and r["FORM_TYPE"] == "F635P3B"
    ]
    assert one_["PER_TOTAL"] != other["PER_TOTAL"]
    for column in ("PER_TOTAL", "FEES_AMT", "REIMB_AMT", "ADVAN_AMT"):
        one_[column], other[column] = other[column], one_[column]
    site.publish()
    with pytest.raises(Killed):
        base.run_state(DiesAfterOneBatch(conn), site, store, state, TODAY, now=hours(0))
    assert spend(conn, GOOGLE) == total and money(conn) != before
    after = money(conn)
    run = load(conn, store, state, site, 1)
    assert not run.counts["reports_changed"] and money(conn) == after


def money(conn: Any) -> Any:
    return query(
        conn, "select source_key, compensation from core.lobby_reports"
        " where starts_with(source_key, %s) order by 1", GOOGLE,
    )  # fmt: skip


def test_batches_never_part_a_filing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base, "BATCH", 3)
    keys = ["a:1", "b:1", "a:2", "c:1", "c:2", "c:3", "c:4", "d:1", "e:1"]
    got = base.batches([{"source_key": k} for k in keys], lambda key: key.split(":")[0])
    assert [[r["source_key"] for r in batch] for batch in got] == [
        ["a:1", "a:2", "b:1"], ["c:1", "c:2", "c:3", "c:4"], ["d:1", "e:1"],
    ]  # fmt: skip


# --- a report that cannot be read, and whose it is ------------------------------------------------

ETS, VALLEY = "ca:2024q1:C25914:", "ca:2024q1:1281855:"


def unread_file(site: Zip, *, placed: bool) -> None:
    """One organization's quarter is gone. The newest amendment of another's cannot be read, and
    only when the older one is there does the file say whose it is."""
    _, found = site.tables[ca.COVERS]
    found[:] = [dict(r) for r in Zip().tables[ca.COVERS][1] if r["FILING_ID"] != "2913849"]
    (newest,) = [r for r in found if (r["FILING_ID"], r["AMEND_ID"]) == ("2907342", "1")]
    newest["RCPCMTE_ID"] = None  # type: ignore[assignment]
    if not placed:
        found[:] = [r for r in found if (r["FILING_ID"], r["AMEND_ID"]) != ("2907342", "0")]
    site.publish()


def test_a_row_that_becomes_protected_is_not_removed(conn: Any, store: DirStore) -> None:
    state, site = california(conn), Zip()
    load(conn, store, state, site, -24)
    lost = live(conn, VALLEY)
    unread_file(site, placed=True)
    run = load(conn, store, state, site, 0)
    assert lost and run.counts["reports_missed"] == len(lost)
    unread_file(site, placed=False)  # the reports, the unread id and its count are the same
    run = load(conn, store, state, site, 21)
    assert run.counts["reports_unread"] == 1 and not run.counts["reports_removed"]
    assert live(conn, VALLEY) == lost and live(conn, ETS)
    load(conn, store, state, site, 60)
    assert live(conn, VALLEY) == lost


def test_a_held_row_that_stops_being_protected_is_noted(conn: Any, store: DirStore) -> None:
    state, site = california(conn), Zip()
    load(conn, store, state, site, -24)
    lost = live(conn, VALLEY)
    unread_file(site, placed=False)
    run = load(conn, store, state, site, 0)
    assert lost and not run.counts["reports_missed"]
    unread_file(site, placed=True)
    run = load(conn, store, state, site, 21)
    assert run.counts["reports_missed"] == len(lost) and live(conn, VALLEY) == lost
    run = load(conn, store, state, site, 41)
    assert run.counts["reports_removed"] == len(lost) and not live(conn, VALLEY)
    assert live(conn, ETS)  # its own report still cannot be read


# --- the time of a read ---------------------------------------------------------------------------


def test_the_wait_is_between_the_reads_of_the_slice(
    conn: Any, store: DirStore, colorado: str
) -> None:
    """The runs start 20 hours apart, and the later one reaches the year sooner."""

    def run(start: float, reached: float) -> Any:
        site = without_frazier()

        def clock() -> datetime:
            there = any("2025-2026" in url for url in site.asked)
            return hours(reached if there else start)

        got = base.run_state(conn, site, store, co(), TODAY, now=clock)
        assert not got.errors
        return got

    assert run(0, 1).counts["reports_missed"] == 1
    assert entry(conn, co(), "2025-2026")["missed"] == {"2026-12-22T07:00:00+00:00": [colorado]}
    assert not run(20, 20 + 5 / 60).counts["reports_removed"]
    assert live(conn, FRAZIER) == [colorado]
    assert run(20.5, 21).counts["reports_removed"] == 1


def test_a_note_keeps_the_part_of_a_second(conn: Any, store: DirStore, colorado: str) -> None:
    first = 0.9 / 3600
    load(conn, store, co(), without_frazier(), first)
    load(conn, store, co(), without_frazier(), 20 + 0.5 / 3600)
    assert live(conn, FRAZIER) == [colorado]
    load(conn, store, co(), without_frazier(), 20 + first)
    assert not live(conn, FRAZIER)


# --- a state that names no filing -----------------------------------------------------------------


class New:
    """A state's loader with nothing said of its filings."""

    abbr, source = "co", "new-lobby"
    jurisdiction = co().jurisdiction

    def __init__(self, paid: dict[str, int]) -> None:
        self.paid = paid

    def slices(self, floor: int, today: date) -> list[str]:
        return ["2025"]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(2025, 1, 1), date(2025, 12, 31)

    def read(self, slice_id: str, floor: int, fetch: Any, last: dict[str, Any]) -> base.Slice:
        raw_id = fetch.get(next(iter(fetch.client.pages))).raw_id  # any page: a row names its own
        return base.Slice(base.digest_of(repr(self.paid)), {}, lambda: self._build(raw_id))

    def _build(self, raw_id: int) -> list[base.Report]:
        start, end = self.period("2025")
        return [
            base.Report(
                f"zz:2025:{who}", who, f"Lobbyist {who}", f"Client {who}", start, end,
                "https://example.org", compensation=Decimal(paid), raw_id=raw_id,
            )
            for who, paid in self.paid.items()
        ]  # fmt: skip


def test_a_state_that_names_no_filing_loses_nothing_early(conn: Any, store: DirStore) -> None:
    paid = {str(n): 100 for n in range(6)}
    load(conn, store, New(paid), Site("co"), -24)
    changed = {**paid, "1": 200, "9": 100}  # another row of the year changed, and one is new
    del changed["0"]
    run = load(conn, store, New(changed), Site("co"), 0)
    assert run.counts["reports_changed"] == run.counts["reports_added"] == 1
    assert run.counts["reports_missed"] == 1 and not run.counts["reports_removed"]
    assert live(conn, "zz:2025:0") == ["zz:2025:0"]
    run = load(conn, store, New(changed), Site("co"), 20)
    assert run.counts["reports_removed"] == 1 and not live(conn, "zz:2025:0")


def lists_without(abbr: str) -> tuple[Lists, str]:
    """A state's lists with one report gone and another row of its list changed, and the start of
    the keys the gone rows have."""
    site = Lists(abbr.split("-")[0])

    def ohio_(body: bytes) -> bytes:
        found = [r for r in rows_of(body) if r[1:4] != ["2U", "Ryan", "Stenger"]]
        return as_csv([r for r in found if not (r[1:4] == ["2U", "", ""] and "SB 462" in r[4])])

    def maryland_(body: bytes) -> bytes:
        found = [r for r in rows_of(body) if r[3] != "1199 SEIU"]  # its total goes too
        return as_csv([[c.replace("AbbVie Inc.", "ABBVIE INC.") for c in r] for r in found])

    def registered(found: list[dict[str, Any]]) -> None:
        found[:] = [r for r in found if r["FullNameLastFirst"] != "Abel, John"]
        for row in found:
            if row["FullNameLastFirst"] == "Ableser, Edward":
                row["Employers"] += "<b>A New Client</b>, REDACTED <br/>"

    def spending(found: list[dict[str, Any]]) -> None:
        found[:] = [r for r in found if r["FullNameLastFirst"] != "Ableser, Edward"]
        for row in found:
            if row["FullNameLastFirst"] == "Anderson, Christopher":
                row["Expenditures"] = row["Expenditures"].replace("$6703", "$6704")

    if abbr == "oh":
        site.edit("StartingPeriodId=208", ohio_)
        return site, "oh:2026:05:"
    if abbr == "md":
        site.edit("registration_lobbying_year%5D=2024", maryland_)
        return site, "md:2025:"
    if abbr == "nv-r":
        nv_edit(site, "LobbyistAndClients/83rd2025", registered)
        return site, "nv:2025:r:"
    nv_edit(site, "LobbyistExpenditures/83rd2025", spending)
    return site, "nv:2025:x:"


@pytest.mark.parametrize("abbr", ["oh", "md", "nv-r", "nv-x"])
def test_the_later_states_lose_nothing_early(later: Any, store: DirStore, abbr: str) -> None:
    state = LATER[abbr.split("-")[0]]
    load(later, store, state(), Lists(abbr.split("-")[0]), -24)
    site, prefix = lists_without(abbr)
    before = live(later, prefix)
    run = load(later, store, state(), site, 0)
    gone = run.counts["reports_missed"]
    assert gone and not run.counts["reports_removed"]
    assert run.counts["reports_changed"] + run.counts["reports_added"]
    assert set(before) <= set(live(later, prefix))
    load(later, store, state(), site, 19)
    assert set(before) <= set(live(later, prefix))
    run = load(later, store, state(), site, 20)
    assert run.counts["reports_removed"] == gone
    assert len(set(before) - set(live(later, prefix))) == gone
    if abbr == "md":  # a registration and a total
        assert {key.split(":")[2] for key in set(before) - set(live(later, prefix))} == {"r", "a"}


# --- the cost of a run that finds nothing new -----------------------------------------------------


class Spy:
    """A connection that keeps the statements it is given."""

    def __init__(self, real: Any) -> None:
        self.real, self.said = real, []  # type: ignore[var-annotated]

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)

    def cursor(self) -> Any:
        said, cur = self.said, self.real.cursor()

        class Cursor:
            def __getattr__(self, name: str) -> Any:
                return getattr(cur, name)

            def execute(self, sql: str, args: Any = ()) -> Any:
                said.append(" ".join(sql.split()))
                return cur.execute(sql, args)

        return Cursor()


def test_a_waiting_note_costs_an_unchanged_run_nothing(
    conn: Any, store: DirStore, colorado: str
) -> None:  # fmt: skip
    def said(site: Site, at: float) -> list[str]:
        spy = Spy(conn)
        load(spy, store, co(), site, at)
        return spy.said

    load(conn, store, co(), without_frazier(), 0)
    kept = cursor_version(conn), versions(conn)
    waiting = said(without_frazier(), 1)
    assert (cursor_version(conn), versions(conn)) == kept
    load(conn, store, co(), without_frazier(), 20)
    assert not live(conn, FRAZIER)
    assert waiting == said(without_frazier(), 21)  # the same pages, and no note
    wrote = {s.split("(")[0].split(" set ")[0].strip() for s in waiting
             if s.startswith(("insert", "update", "delete", "create"))}  # fmt: skip
    assert wrote == {
        "insert into ingest.runs", "update ingest.runs", "insert into ingest.raw_objects",
    }  # fmt: skip
