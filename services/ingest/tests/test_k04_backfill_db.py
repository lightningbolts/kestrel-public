"""K-04 importers against the local database, from fixtures only.

Every test runs as kestrel_normalizer inside one transaction that is rolled back, so it works
on an empty database and on one that already holds a full backfill.

Covers: the Seattle lookup (three districts), current party, district, and term for the
fixture members, idempotency (a second import writes nothing), and backfill silence (no
events, and the normalizer cannot write deliveries at all).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, RawObject, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.congress.legislators import import_legislators
from kestrel_ingest.congress.store import importer as billstatus_importer
from kestrel_ingest.districts.lookup import districts_at
from kestrel_ingest.districts.tiger import cd_importer, import_sld
from kestrel_ingest.people.openstates import importer_for

FIXTURES = Path(__file__).parent / "fixtures" / "k04"
TODAY = date(2026, 11, 19)
SEATTLE = (-122.3301, 47.6038)
Importer = Callable[[Any, Run, list[RawObject]], None]


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        yield c
    finally:
        c.rollback()
        c.close()


def billstatus_zip() -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for p in sorted((FIXTURES / "billstatus").glob("*.xml")):
            z.writestr(p.name, p.read_bytes())
    return buf.getvalue()


def load(
    conn: Any, store: DirStore, adapter: str, importer: Importer, files: list[tuple[str, bytes]]
) -> Run:
    run = Run(conn, adapter, "backfill", commit_every=None)
    raws = [record_raw(conn, store, run.id, adapter, url, body) for url, body in files]
    importer(conn, run, raws)
    run.finish()
    assert run.errors == []
    return run


def fixture_files(sub: str, pattern: str, prefix: str) -> list[tuple[str, bytes]]:
    return [(prefix + p.name, p.read_bytes()) for p in sorted((FIXTURES / sub).glob(pattern))]


def load_all(conn: Any, tmp: Path) -> dict[str, Run]:
    store = DirStore(tmp)
    tiger = "https://www2.census.gov/geo/tiger/TIGER2026/"
    runs = {
        "cd": load(
            conn,
            store,
            "census-tiger",
            cd_importer(119),
            [
                (
                    f"{tiger}CD/tl_2025_53_cd119.zip",
                    (FIXTURES / "tiger/tl_2025_53_cd119.zip").read_bytes(),
                )
            ],
        ),
        "sld": load(
            conn,
            store,
            "census-tiger",
            import_sld,
            [
                (
                    f"{tiger}SLDU/tl_2026_53_sldu.zip",
                    (FIXTURES / "tiger/tl_2026_53_sldu.zip").read_bytes(),
                ),
                (
                    f"{tiger}SLDL/tl_2026_53_sldl.zip",
                    (FIXTURES / "tiger/tl_2026_53_sldl.zip").read_bytes(),
                ),
            ],
        ),
        "legislators": load(
            conn,
            store,
            "congress-legislators",
            lambda c, r, raws: import_legislators(c, r, raws, today=TODAY),
            fixture_files(
                "legislators", "*.yaml", "https://unitedstates.github.io/congress-legislators/"
            ),
        ),
        "people": load(
            conn,
            store,
            "openstates-people",
            importer_for("wa", today=TODAY),
            fixture_files(
                "people",
                "*.yml",
                "https://raw.githubusercontent.com/openstates/people/main/data/wa/legislature/",
            ),
        ),
        "billstatus": load(
            conn,
            store,
            "govinfo-billstatus",
            billstatus_importer(today=TODAY),
            [("https://www.govinfo.gov/bulkdata/BILLSTATUS/test/fixtures.zip", billstatus_zip())],
        ),
    }
    return runs


def count(conn: Any, sql: str, *args: Any) -> int:
    cur = conn.cursor()
    cur.execute(sql, args)
    return int(cur.fetchone()[0])


def test_seattle_point_has_three_districts(conn: Any, tmp_path: Path) -> None:
    load_all(conn, tmp_path)
    found = {(m.chamber_id, m.code) for m in districts_at(conn, *SEATTLE, on=TODAY)}
    assert found == {("us-lower", "WA-7"), ("wa-upper", "34"), ("wa-lower", "34")}


def test_current_members_have_party_district_and_term(conn: Any, tmp_path: Path) -> None:
    load_all(conn, tmp_path)
    cur = conn.cursor()
    cur.execute(
        "select coalesce(p.bioguide_id, p.ocd_person_id), r.chamber_id, r.party, r.start_date,"
        " d.code, r.seat_label from core.person_roles r join core.people p on p.id = r.person_id"
        " left join core.districts d on d.id = r.district_id where r.end_date is null"
        " and (p.bioguide_id = any(%s) or p.ocd_person_id like any(%s))",
        (
            ["J000298", "M001111", "C000127"],
            ["ocd-person/c9f41cc2%", "ocd-person/d3e64eee%", "ocd-person/950b27fd%"],
        ),
    )
    rows = {r[0][:19]: tuple(r[1:]) for r in cur.fetchall()}
    assert rows["J000298"] == ("us-lower", "Democratic", date(2017, 1, 3), "WA-7", None)
    assert rows["M001111"][:2] == ("us-upper", "Democratic")
    assert rows["M001111"][3:] == (None, "WA, Class 3")
    assert rows["ocd-person/c9f41cc2"] == ("wa-lower", "Democratic", date(2010, 1, 10), "34", None)
    assert rows["ocd-person/950b27fd"][0] == "wa-upper"
    assert rows["ocd-person/950b27fd"][3] == "34"


def test_bills_are_stored_with_actions_and_sponsors(conn: Any, tmp_path: Path) -> None:
    load_all(conn, tmp_path)
    cur = conn.cursor()
    cur.execute(
        "select b.identifier, b.stage, b.executive_action, b.session_law_cite,"
        " (select count(*) from core.bill_actions a"
        " where a.bill_id = b.id and a.removed_at is null),"
        " (select count(*) from core.bill_sponsors s"
        " where s.bill_id = b.id and s.person_id is not null)"
        " from core.bill_source_ids i join core.bills b on b.id = i.bill_id"
        " where i.source = 'govinfo' and i.source_key = 'us-119-hjres-106'"
    )
    identifier, stage, executive, cite, actions, matched = cur.fetchone()
    assert (identifier, stage, executive, cite) == (
        "H.J.Res. 106",
        "enacted",
        "signed",
        "Public Law 119-50",
    )
    assert actions == 22
    assert matched == 1  # Begich, from the legislators fixture
    assert (
        count(conn, "select count(*) from core.committees where source_key = 'govinfo/hsii00'") == 1
    )


def test_second_import_writes_nothing(conn: Any, tmp_path: Path) -> None:
    load_all(conn, tmp_path)
    again = load_all(conn, tmp_path / "again")
    for name, run in again.items():
        written = {
            k: v
            for k, v in run.counts.items()
            if v and not k.endswith(("unchanged", "skipped", "without_party"))
        }
        assert written == {}, f"{name} wrote {written}"


def test_backfill_writes_no_events(conn: Any, tmp_path: Path) -> None:
    before = count(conn, "select count(*) from core.bill_events")
    runs = load_all(conn, tmp_path)
    assert count(conn, "select count(*) from core.bill_events") == before
    assert all(r.is_backfill for r in runs.values())
    # Deliveries come only from events, and the normalizer cannot write them at all.
    assert not count(
        conn,
        "select (case when has_schema_privilege('kestrel_normalizer', 'app', 'usage')"
        " then has_table_privilege('kestrel_normalizer', 'app.deliveries', 'insert')"
        " else false end)::int",
    )


def test_every_bill_goes_through_the_shared_committer(
    conn: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Decision 0008: the BILLSTATUS import hands each bill to pipeline.commit, the one writer
    of core bills, as a backfill run."""
    from kestrel_ingest.pipeline import commit

    calls: list[tuple[str, str, str]] = []
    real = commit._write

    def spy(c: Any, snap: Any, run_id: int, run_kind: Any, *rest: Any) -> Any:
        calls.append((snap.source, snap.source_key, run_kind))
        return real(c, snap, run_id, run_kind, *rest)

    monkeypatch.setattr(commit, "_write", spy)
    load_all(conn, tmp_path)
    assert len(calls) == len(list((FIXTURES / "billstatus").glob("*.xml")))
    assert {(source, kind) for source, _, kind in calls} == {("govinfo", "backfill")}
    assert ("govinfo", "us-119-hjres-106", "backfill") in calls


def test_full_listing_closes_departed_members(conn: Any, tmp_path: Path) -> None:
    load_all(conn, tmp_path)
    files = fixture_files(
        "people",
        "*.yml",
        "https://raw.githubusercontent.com/openstates/people/main/data/wa/legislature/",
    )
    kept = [f for f in files if "Brianna-Thomas" not in f[0]]
    load(
        conn,
        DirStore(tmp_path / "listing"),
        "openstates-people",
        importer_for("wa", today=TODAY, listing=[url for url, _ in kept]),
        kept,
    )
    cur = conn.cursor()
    cur.execute(
        "select r.end_date, r.end_reason from core.person_roles r join core.people p"
        " on p.id = r.person_id where p.ocd_person_id = %s order by r.start_date desc limit 1",
        ("ocd-person/d3e64eee-6a6f-45e4-b47a-bf22e8279670",),
    )
    assert tuple(cur.fetchone()) == (TODAY, "other")
    cur.execute(
        "select count(*) from core.person_roles r join core.people p on p.id = r.person_id"
        " where p.ocd_person_id = 'ocd-person/c9f41cc2-815d-4a97-b354-b6ef3383c1e1'"
        " and r.end_date is null"
    )
    assert cur.fetchone()[0] == 1


def test_a_profile_made_first_by_the_roster_takes_the_ocd_id(conn: Any, tmp_path: Path) -> None:
    """Decision 0053: when another loader (the Washington roster) made a member's profile
    first, the Open States import gives that profile its OCD id instead of making a second."""
    load_all(conn, tmp_path)
    ocd = "ocd-person/d3e64eee-6a6f-45e4-b47a-bf22e8279670"
    cur = conn.cursor()
    cur.execute("update core.people set ocd_person_id = null where ocd_person_id = %s", (ocd,))
    cur.execute(
        "select p.id from core.people p join core.person_roles r on r.person_id = p.id"
        " where p.family_name = 'Thomas' and r.chamber_id = 'wa-lower' and r.end_date is null"
    )
    (first,) = {r[0] for r in cur.fetchall()}
    run = load(
        conn,
        DirStore(tmp_path / "again"),
        "openstates-people",
        importer_for("wa", today=TODAY),
        fixture_files(
            "people",
            "*.yml",
            "https://raw.githubusercontent.com/openstates/people/main/data/wa/legislature/",
        ),
    )
    assert run.counts["people_adopted"] == 1
    cur.execute("select id from core.people where ocd_person_id = %s", (ocd,))
    assert [r[0] for r in cur.fetchall()] == [first]
