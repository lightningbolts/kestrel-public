"""K-1034, decision 0905: the strict rule for organizations that are certainly one, the listing a
person reads, which changes nothing."""

from __future__ import annotations

import csv
import random
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from itertools import product
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest import orgs as shared_orgs
from kestrel_ingest.backfill.seed import US
from kestrel_ingest.identity import WA
from kestrel_ingest.lobbying import duplicates, rollups
from kestrel_ingest.lobbying import orgs as pdc_orgs
from kestrel_ingest.lobbying.duplicates import INITIALS, SMALL_WORDS, SPACING, Org, block, match
from test_k07_live_db import HOST
from test_k939_lobby_rollups import (  # noqa: F401
    Q1,
    Q2,
    client,
    conn,
    filing,
    one,
    registrant,
    rows,
    seeded,
)
from test_k957_synthetic import org_id
from test_k959_rollup_scope import four  # noqa: F401

# --- the rule ------------------------------------------------------------------------------------


def named(name: str, id_: str = "") -> Org:
    return Org(id_ or name, name, pdc_orgs.normalize_org_name(name))


@pytest.mark.parametrize(
    ("a", "b", "rule"),
    [
        ("Alliance for Child and Family Services", "Alliance Child Family Services", SMALL_WORDS),
        ("Acme Co of Texas", "Acme Texas", SMALL_WORDS),
        ("Smith and Company Growers", "Smith Growers", SMALL_WORDS),
        ("Texas Alliance for Child and Family Services",
         "Texas Alliance for Child and Family Services (TACFS)", INITIALS),
        ("TACFS Texas Alliance for Child and Family Services",
         "Texas Alliance for Child and Family Services", INITIALS),
        ("Texas Health Care Association", "Texas Healthcare Association", SPACING),
        # Another word, another order, two initials, two words: never.
        ("Texas Alliance for Child and Family Services",
         "Texas Alliance for Child and Family Services Tacoma", None),
        ("Texas Alliance for Child and Family Services",
         "Texas Alliance for Child and Family Services TACF", None),
        ("Growers Alliance", "Growers Alliance GA", None),
        ("UC Health", "UCHealth", None),
        ("Alliance of Growers", "Growers Alliance", None),
        ("American Bankers Association", "American Bakers Association", None),
        ("Travis County Municipal Utility District No 11",
         "Travis County Municipal Utility District No 12", None),
        ("Inc and Co", "The Company of", None),
    ],
)  # fmt: skip
def test_two_names_match_by_the_three_rules_only(a: str, b: str, rule: str | None) -> None:
    assert match(named(a), named(b)) == rule
    assert match(named(b), named(a)) == rule


@pytest.mark.parametrize(
    ("a", "b", "why"),
    [
        ("Travis County Municipal Utility District No 11",
         "Travis County Municipal Utility District No 12", "different numbers"),
        ("Utility District No 1 1", "Utility District No 11", "different numbers"),
        ("Utility District No 1A", "Utility District No 1C", "different chapter"),
        ("Teachers Local District A B", "Teachers Local District AB", "different chapter"),
        ("Port of New Port Growers", "Port of Newport Growers", "a place"),
        ("Habitat for Humanity, IN", "Habitat for Humanity", "a place"),
        ("Growers Alliance Texas", "Growers Alliance", "a place"),
        ("Growers Alliance TX", "Growers Alliance", "a place"),
        ("Growers Alliance Travis", "Growers Alliance", "a place"),
        # The state as filed, in any place, before a suffix or a small word is dropped.
        ("Alder Growers of Peas, PA", "Alder Growers Peas, NV", "a place"),
        ("Alder Growers of Peas (PA)", "Alder Growers Peas", "a place"),
        ("Alder Growers of Peas of PA", "Alder Growers Peas", "a place"),
        ("Alder Growers of Peas NV", "Alder Growers Peas", "a place"),
        ("Alder Growers of Peas, N.V.", "Alder Growers Peas", "a place"),
        ("Alder Growers of Peas, CO", "Alder Growers Peas", "a place"),
        ("ALDER GROWERS OF PEAS CO", "ALDER GROWERS PEAS", "a place"),
        ("CO Alder Growers of Peas", "Alder Growers Peas", "a place"),
        ("IN Alder Growers Peas", "Alder Growers Peas", "a place"),
        ("Alder Growers of Peas of IN", "Alder Growers Peas", "a place"),
        ("Alder Growers of Peas (formerly Peas of Texas)", "Alder Growers Peas", "a place"),
        ("Smith Growers Firm (on behalf of Acme)", "Smith and Growers Firm", "'on behalf of'"),
    ],
)  # fmt: skip
def test_a_difference_that_tells_two_bodies_apart_blocks(a: str, b: str, why: str) -> None:
    for x, y in ((a, b), (b, a)):
        assert (block(named(x), named(y)) or "").startswith(why)


def test_equal_numbers_and_places_do_not_block() -> None:
    a = named("Travis County Utility District No 011 of Texas")
    b = named("Travis County Utility District No 11 Texas")
    assert block(a, b) is None


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Alder Growers of Peas, PA", "Alder Growers Peas (PA)"),
        ("Alder Growers of Peas Co.", "Alder Growers Peas"),
        ("ALDER GROWERS OF PEAS & CO", "Alder Growers Peas"),
        ("Alder Growers in Peas", "Alder Growers Peas"),
        ("ALDER GROWERS CO-OP OF PEAS", "Alder Growers Co-op Peas"),
    ],
)
def test_the_same_state_or_a_company_word_does_not_block(a: str, b: str) -> None:
    assert block(named(a), named(b)) is None


def test_the_fuller_name() -> None:
    assert max(
        ["ACME ALLIANCE GROWERS", "Acme Alliance Growers", "Acme Growers"], key=duplicates.fullness
    ) == "Acme Alliance Growers"  # fmt: skip
    # A note about who filed is no part of the name.
    assert duplicates.fullness("City of Kirkland (contracted through BMcConsulting)") == (
        duplicates.fullness("City of Kirkland")
    )


def test_candidates_find_each_pair_once() -> None:
    names = ["Acme Growers of Peas", "Acme Growers Peas", "Acme Growers and Peas", "Other Body"]
    pairs = list(duplicates.candidates([named(n) for n in names]))
    assert len(pairs) == len({p.key for p in pairs}) == 3


# --- the database --------------------------------------------------------------------------------

WORDS = ("Alder Birch Cedar Dogwood Elder Fir Ginkgo Hazel Ivy Juniper Katsura Larch Maple Nutmeg"
         " Oak Pine Quince Rowan Spruce Teak Umber Viburnum Willow Yew").split()  # fmt: skip


def rename(db: Any, id_: str, name: str) -> None:
    one(
        db,
        "update core.orgs set name = %s, normalized_name = %s where id = %s",
        name,
        shared_orgs.normalize_org_name(name),
        id_,
    )


def twins(db: Any, pairs: list[tuple[int, int]]) -> None:
    """Give each pair of synthetic organizations two spellings of one name."""
    for i, (a, b) in enumerate(pairs):
        full, short = f"{WORDS[i]} Alliance of Growers", f"{WORDS[i]} Alliance Growers"
        rename(db, org_id(a), full if i % 2 else short)
        rename(db, org_id(b), short if i % 2 else full)


def written(db: Any) -> list[Any]:
    """Where a write by mistake would show."""
    return [
        rows(db, f"select x::text from {t} x order by 1")
        for t in ("core.orgs", "core.org_match_queue", "ingest.runs", "ingest.cursors",
                  "core.follow_events", "core.lobby_org_periods")
    ]  # fmt: skip


TOTALS = (
    "select jurisdiction_id, period_start::text, spend, spend_low, spend_high, reports, filers,"
    " bills, reports_no_amount from core.lobby_jurisdiction_periods order by 1, 2"
)


def listing(db: Any) -> duplicates.Listing:
    found = duplicates.find(db)
    db.commit()
    return found


# Firms with a client of their own, and organizations of every kind.
PAIRS = [(n, 40 + n) for n in range(1, 9)] + [(100 + 7 * n, 103 + 7 * n) for n in range(16)]


@pytest.fixture
def ready(conn: Any, four: dict[str, str]) -> Iterator[Any]:  # noqa: F811
    twins(conn, PAIRS)
    # An organization merged into one of the pair before: the figures count its filings too.
    one(conn, "update core.orgs set merged_into = %s where id = %s", org_id(100), org_id(571))
    one(conn, "update core.orgs set merged_into = %s where id = %s", org_id(103), org_id(572))
    assert rollups.refresh(conn) is not None
    yield conn


def test_a_moving_total_is_listed_with_its_figures(ready: Any) -> None:
    db = ready
    found = listing(db)
    assert len(found.groups) + len(found.moving) == len(PAIRS), found.left_out
    assert len(found.groups) >= 8 and len(found.moving) >= 2
    assert {duplicates._row(found, g, g.pairs[0])["totals_move"] for g in found.moving} == {"yes"}
    # The figures are the ones a real rollup gives, for the groups listed and for no other.
    spend = (
        "select period_start::text, spend from core.lobby_jurisdiction_periods"
        " where jurisdiction_id = %s"
    )
    start = dict(rows(db, spend, US))
    for g in found.moving + found.groups[:6]:
        ids = [o.id for o in g.merged]
        one(db, "update core.orgs set merged_into = %s where id = any(%s::uuid[])",
            g.survivor.id, ids)  # fmt: skip
        rollups.refresh(db, place=US)
        now = dict(rows(db, spend, US))
        want = {str(m[0]): (Decimal(m[3]), Decimal(m[4])) for m in g.moves}
        got = {p: (start[p], now[p]) for p in start if start[p] != now[p]}
        assert got == want, g.shown
        one(db, "update core.orgs set merged_into = null where id = any(%s::uuid[])", ids)
    # Every other group joined at once moves no figure of any place.
    rollups.refresh(db)
    totals = rows(db, TOTALS)
    for g in found.groups:
        one(db, "update core.orgs set merged_into = %s where id = any(%s::uuid[])",
            g.survivor.id, [o.id for o in g.merged])  # fmt: skip
    rollups.refresh(db)
    assert rows(db, TOTALS) == totals


def test_the_command_writes_three_files_and_nothing_else(
    ready: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    db = ready
    name = one(db, "select current_database()")
    # A login that may write anything: the read-only transaction alone must stop a write.
    monkeypatch.setenv(
        "KESTREL_NORMALIZER_DATABASE_URL", f"postgres://kestrel:kestrel@{HOST}:5432/{name}"
    )
    out = tmp_path / "pairs.csv"
    state = written(db)
    db.commit()
    assert duplicates.main(["list", "--out", str(out)]) == 0
    said = capsys.readouterr().out
    assert "by rule: small words" in said and "by place: " in said
    listed = list(csv.DictReader(out.open()))
    assert listed and {r["totals_move"] for r in listed} == {"no"}
    moving = list(csv.DictReader((tmp_path / "pairs-totals-move.csv").open()))
    assert moving and all(r["place_before"] != r["place_after"] for r in moving)
    assert (tmp_path / "pairs-left-out.csv").exists()

    find = duplicates.find

    def writes(c: Any) -> duplicates.Listing:
        found = find(c)
        c.cursor().execute("update core.orgs set name = 'x'")
        return found

    monkeypatch.setattr(duplicates, "find", writes)
    with pytest.raises(Exception, match="read-only transaction"):
        duplicates.main(["list", "--out", str(out)])
    assert written(db) == state


# --- small cases, over hand-written period rows --------------------------------------------------


def add(db: Any, name: str, places: dict[str, int], pdc: str | None = None) -> str:
    id_ = str(
        one(
            db,
            "insert into core.orgs (name, normalized_name, pdc_filer_id) values (%s, %s, %s)"
            " returning id",
            name,
            shared_orgs.normalize_org_name(name),
            pdc,
        )
    )
    for j, n in places.items():
        one(
            db,
            "insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start, period_end,"
            " name, basis, reports, filers, bills) values (%s, %s, '2025-01-01', '2025-12-31', %s,"
            " 'pdc-l2', %s, 1, 0)",
            id_, j, name, n,
        )  # fmt: skip
    return id_


@pytest.fixture
def still(conn: Any, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    monkeypatch.setattr(rollups, "refresh", lambda *a, **k: None)
    return conn


def why(found: duplicates.Listing) -> dict[frozenset[str], str]:
    return {p.key: reason for p, reason in found.left_out}


def test_who_survives_and_what_is_left_out(still: Any) -> None:
    db = still
    a = add(db, "ALDER GROWERS OF PEAS", {WA: 5})
    b = add(db, "Alder Growers Peas", {WA: 2, US: 2})
    tie1 = add(db, "Birch Growers Peas", {WA: 3})
    tie2 = add(db, "Birch Growers and Peas", {WA: 3})
    # All three match, in one place.
    three = [
        add(db, f"Cedar {w}Growers Peas", {WA: n}) for n, w in enumerate(("", "and ", "of "), 1)
    ]
    # The middle name matches both others, which do not match each other.
    fir = ("Fir Health Care Growers Fhcg", "Fir Health Care Growers", "Fir Healthcare Growers")
    chain = [add(db, n, {WA: 1}) for n in fir]
    pdc = [add(db, "Elder Growers Peas", {WA: 1}, "P1"),
           add(db, "Elder Growers of Peas", {WA: 1}, "P2")]  # fmt: skip
    apart = [add(db, "Hazel Growers Peas", {WA: 1}), add(db, "Hazel Growers of Peas", {US: 1})]
    kept = [add(db, "Ivy Growers Peas", {WA: 1}), add(db, "Ivy Growers of Peas", {WA: 1})]
    one(
        db,
        "insert into core.org_match_queue (raw_name, normalized_name, candidate_org_id, source,"
        " status) values ('x', 'ivy growers of peas', %s, 'lda', 'new_org')",
        kept[0],
    )
    number = [add(db, "Oak District 1 1 Peas", {WA: 1}), add(db, "Oak District 11 Peas", {WA: 1})]
    found = listing(db)
    got = {frozenset(o.id for o in g.orgs): (g.survivor.id, g.shown) for g in found.groups}
    assert got == {
        frozenset((a, b)): (a, "ALDER GROWERS OF PEAS"),
        frozenset((tie1, tie2)): (tie1, "Birch Growers and Peas"),
        frozenset(three): (three[2], "Cedar and Growers Peas"),
    }
    left = why(found)
    assert "do not all match" in left[frozenset(chain[:2])]
    assert "do not all match" in left[frozenset(chain[1:])]
    assert left[frozenset(pdc)] == "both carry a PDC id"
    assert left[frozenset(apart)] == "no place where both report"
    assert left[frozenset(kept)] == "a reviewer already decided this pair"
    assert left[frozenset(number)] == "different numbers"


def test_a_firm_and_its_client_under_one_name_would_move_the_total(
    conn: Any,  # noqa: F811
    seeded: dict[str, str],  # noqa: F811
) -> None:
    """The trap in one case: one row files for itself, the other is a firm's client."""
    a, b = add(conn, "Alder Growers Peas", {}), add(conn, "Alder Growers of Peas", {})
    registrant(conn, 90, "Alder Growers Peas", a)
    client(conn, 901, 90, "Alder Growers Peas", a, self_select=True)
    client(conn, 902, 3, "Alder Growers of Peas", b)
    filing(conn, 90, 901, Q1, expenses="700")
    filing(conn, 3, 902, Q1, income="300")
    rollups.refresh(conn)
    [g] = listing(conn).moving
    [(start, before, after, place, moved)] = g.moves
    assert (start, before, after) == ("2025-01-01", Decimal(1000), Decimal(700))
    assert place - moved == Decimal(300)


# --- what an outside review found ----------------------------------------------------------------


def pair(db: Any, pdc: str | None = None) -> tuple[str, str]:
    return (add(db, "Alder Growers Peas", {WA: 5}),
            add(db, "Alder Growers of Peas", {WA: 2}, pdc))  # fmt: skip


def test_no_family_gets_two_pdc_ids(still: Any) -> None:
    db = still
    a, b = pair(db, "P1")
    one(db, "update core.orgs set merged_into = %s where id = %s", a, b)
    c = add(db, "Alder and Growers Peas", {WA: 1}, "P2")
    found = listing(db)
    assert found.groups == [] and why(found)[frozenset((a, c))] == "both carry a PDC id"


def test_the_federal_figures_equal_the_rollup_in_every_nullable_case(
    conn: Any,  # noqa: F811
    seeded: dict[str, str],  # noqa: F811
) -> None:
    """Every mix of an organization or none on each side, self_select true, false or null, and
    amounts, zeros and nulls: each case in a quarter of its own, against a real rollup."""
    r = random.Random(1034)
    cases = list(product((True, False), (True, False), (None, False, True)))
    quarters = [date(1950 + n // 2, 1 if n % 2 == 0 else 4, 1) for n in range(12 * len(cases))]
    ids = {}
    for n, start in enumerate(quarters):
        firm_named, client_named, ticked = cases[n % len(cases)]
        w = f"Case{n:03d}"
        a, b = add(conn, f"{w} Growers Peas", {}), add(conn, f"{w} Growers of Peas", {})
        out = add(conn, f"{w} Outside", {})
        k = 10_000 + 10 * n
        sides = [(a, b), (b, out if firm_named else None), (out if client_named else None, a),
                 (r.choice((a, b)), r.choice((a, b)))]  # fmt: skip
        for i, (who, firm) in enumerate(sides):
            registrant(conn, k + i, f"{w} firm {i}", firm)
            client(conn, k + i, k + i, f"{w} client {i}", who, ticked if i else False)
            if i < 2 or r.random() < 0.6:
                filing(conn, k + i, k + i, start, income=r.choice(("100", "100", "0", None)),
                       expenses=r.choice((None, "70", "0")), posted=f"{start.year}-07-15",
                       ftype="Q1" if start.month == 1 else "Q2",
                       no_activity=r.random() < 0.2)  # fmt: skip
        ids[str(start)] = (a, b)
    rollups.refresh(conn)
    spend = ("select period_start::text, spend from core.lobby_jurisdiction_periods"
             " where jurisdiction_id = %s")  # fmt: skip
    # Both report in one place, in a period of its own, so the listing takes the pair.
    for a, b in ids.values():
        for o in (a, b):
            one(conn, "insert into core.lobby_org_periods (org_id, jurisdiction_id, period_start,"
                " period_end, name, basis, reports, filers, bills) values (%s, %s, '1940-01-01',"
                " '1940-03-31', 'x', 'lda-income', 1, 1, 0)", o, US)  # fmt: skip
    before = dict(rows(conn, spend, US))
    found = listing(conn)
    want = {str(m[0]): (m[3], m[4]) for g in found.moving for m in g.moves}
    assert len(found.moving) > 20 and len(found.groups) > 20
    for a, b in ids.values():
        one(conn, "update core.orgs set merged_into = %s where id = %s", a, b)
    rollups.refresh(conn, place=US)
    after = dict(rows(conn, spend, US))
    got = {p: (before[p], after[p]) for p in ids if before.get(p) != after.get(p)}
    # The same quarters exactly; a quarter left with no figure at all is null there and 0 here.
    assert got.keys() == want.keys()
    assert [[x or 0 for x in got[p]] for p in want] == [[x or 0 for x in want[p]] for p in want]


def test_a_group_with_a_pair_in_no_shared_place_is_left_out_whole(still: Any) -> None:
    db = still
    a, b = pair(db)
    c = add(db, "Alder and Growers Peas", {US: 1})
    found = listing(db)
    assert found.groups == [] and set(why(found)) == {
        frozenset(x) for x in ((a, b), (a, c), (b, c))
    }
    assert "not every pair" in why(found)[frozenset((a, b))]


def test_what_the_list_shows_a_reader(still: Any, tmp_path: Path) -> None:
    db = still
    a = add(db, "Birch Growers Peas", {WA: 5, US: 3})
    add(db, "Birch Growers of Peas", {WA: 2}, "P1")
    add(db, "Zinnia Growers Peas", {WA: 1})
    add(db, "Zinnia Growers Company Peas", {WA: 1})
    out = tmp_path / "x.csv"
    duplicates.write_files(listing(db), out)
    first, second = csv.DictReader(out.open())
    assert (first["company_ending_only"], second["company_ending_only"]) == ("yes", "")
    assert first["name_b"].startswith("Zinnia")
    one_side, other = ("a", "b") if second["id_a"] == a else ("b", "a")
    assert {k: second[k] for k in ("shared_places", "survivor_name", "shown_name", "rule")} == {
        "shared_places": "wa", "survivor_name": "Birch Growers Peas",
        "shown_name": "Birch Growers of Peas", "rule": SMALL_WORDS}  # fmt: skip
    got = [second[f"{c}_{x}"] for x in (one_side, other)
           for c in ("reports_there", "reports_in_all", "pdc")]  # fmt: skip
    assert got == ["wa 5", "8", "", "wa 2", "2", "P1"]
