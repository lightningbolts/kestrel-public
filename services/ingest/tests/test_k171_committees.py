"""K-171: committees and seats for every jurisdiction, from fixtures only.

Parser and classifier tests need no database. The database tests run as kestrel_normalizer
inside one transaction that is rolled back (as in test_k04_backfill_db.py), and cover the first
import, idempotency (a second import writes nothing), and the People page seat chart: the
committee kind query the page runs (KIND_SQL in apps/web/lib/data/votePage.ts, read from that
file) gives Alaska House members and U.S. House members kinds other than 'none'.
"""

from __future__ import annotations

import io
import os
import re
import tarfile
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
import yaml
from kestrel_ingest.backfill.rawstore import DirStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import US, ensure_congress, ensure_state
from kestrel_ingest.committee_kinds import classify, kind_for, match_name
from kestrel_ingest.congress import committees as congress
from kestrel_ingest.congress.legislators import import_legislators
from kestrel_ingest.identity import WA
from kestrel_ingest.people import committees as states
from kestrel_ingest.people.openstates import importer_for
from kestrel_ingest.pipeline.committee_seats import current_sessions, seat_role
from kestrel_ingest.pipeline.normalize import content_hash, normalize
from kestrel_ingest.snapshot import BillSnapshot, CommitteeSnap

HERE = Path(__file__).parent
FIXTURES = HERE / "fixtures" / "k171"
K04 = HERE / "fixtures" / "k04"
VOTE_PAGE = HERE.parents[2] / "apps" / "web" / "lib" / "data" / "votePage.ts"
TODAY = date(2026, 11, 27)
AK = "ocd-jurisdiction/country:us/state:ak/government"
LEGISLATORS = "https://unitedstates.github.io/congress-legislators/"
PEOPLE = "https://raw.githubusercontent.com/openstates/people/main/data/ak/legislature/"

# ocd-person ids of the Alaska fixture people.
SCHRAGE = "ocd-person/8ed150a0-45be-4844-abe5-d921c9f5a435"  # House Finance, House Rules
FOSTER = "ocd-person/14f39e67-1604-4eb4-8000-99c699f196a0"  # House Finance
STORY = "ocd-person/7db414a5-dd7e-48a9-aba2-9c0204f93a5c"  # House Education
STUTES = "ocd-person/2d74c456-7818-42bc-a284-63026fbbfc56"  # House Rules chair


def archive() -> bytes:
    """The fixture committee files packed the way the repository archive lays them out."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for p in sorted((FIXTURES / "openstates" / "data").rglob("*.yml")):
            body = p.read_bytes()
            rel = p.relative_to(FIXTURES / "openstates").as_posix()
            info = tarfile.TarInfo(f"people-main/{rel}")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    return buf.getvalue()


# ----- classifier ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("Rules", "rules"),
        ("Rules and Administration Committee", "rules"),
        ("Rules and Executive Appointments", "rules"),
        ("Administrative Rules Review", "policy"),
        ("Appropriations", "fiscal"),
        ("Ways & Means", "fiscal"),
        ("Ways and Means Committee", "fiscal"),
        ("Finance", "fiscal"),
        ("Budget Committee", "fiscal"),
        ("Revenue", "fiscal"),
        ("Revenue and Taxation", "fiscal"),
        ("Fiscal Review", "fiscal"),
        ("Joint Committee on Taxation", "fiscal"),
        ("Legislative Budget & Audit", "fiscal"),
        ("Financial Services Committee", "policy"),
        ("Campaign Finance and Elections", "policy"),
        ("Transportation", "policy"),
        ("Judiciary", "policy"),
        ("Council Health", "policy"),
        ("Task Force on Education Funding", "other"),
        ("Commission on Security and Cooperation in Europe", "other"),
    ],
)
def test_classifier(name: str, kind: str) -> None:
    assert classify(name) == kind


def test_subcommittee_takes_its_parents_kind() -> None:
    assert classify("Defense Subcommittee", "fiscal") == "fiscal"
    assert classify("Budget Subcommittee", "policy") == "policy"


def test_washington_keeps_its_own_table() -> None:
    # wa.json makes Transportation fiscal; the name alone would make it policy.
    assert kind_for(WA, "Transportation", "fiscal") == "fiscal"
    assert kind_for(WA, "Rules", "rules") == "rules"
    assert kind_for(AK, "Transportation", "fiscal") == "policy"


def test_a_snapshot_hashes_the_same_with_stored_kinds() -> None:
    """An adapter that resolves committees to stored rows (New York's) gets back the kind the
    classifier stored, so the snapshot must carry that kind from the first run (K-107)."""

    def bill(*committees: CommitteeSnap) -> BillSnapshot:
        return BillSnapshot(
            source="ny-nysenate",
            source_key="2025/S1234",
            jurisdiction_id="ny",
            session_identifier="2025",
            bill_type="S",
            base_number=1234,
            identifier="S 1234",
            title="T",
            origin_chamber_id="ny-upper",
            committees=committees,
        )

    first = bill(CommitteeSnap(source_key="ny-senate/finance", name="Finance"))
    again = bill(CommitteeSnap(source_key="ny-senate/finance", name="Finance", kind="fiscal"))
    assert normalize(first).committees[0].kind == "fiscal"
    assert content_hash(normalize(first)) == content_hash(normalize(again))
    sub = CommitteeSnap(
        source_key="ny-senate/finance-sub",
        name="Budget Subcommittee",
        classification="subcommittee",
        parent_source_key="ny-senate/finance",
    )
    rules = CommitteeSnap(source_key="ny-senate/finance", name="Rules")
    assert {c.kind for c in normalize(bill(rules, sub)).committees} == {"rules"}


def test_congress_top_committees_keep_their_kinds() -> None:
    # The kinds BILLSTATUS stored on production on 2026-11-27 for top-level committees.
    stored = {
        "Appropriations Committee": "fiscal",
        "Budget Committee": "fiscal",
        "Ways and Means Committee": "fiscal",
        "Finance Committee": "fiscal",
        "Rules Committee": "rules",
        "Rules and Administration Committee": "rules",
        "Agriculture Committee": "policy",
        "Committee on House Administration": "policy",
        "Intelligence (Permanent Select) Committee": "policy",
        "Commission on Security and Cooperation in Europe": "other",
    }
    assert {n: classify(n) for n in stored} == stored


def test_names_match_across_sources() -> None:
    a = "Agriculture, Land Use, Natural Resources, and Water"
    assert match_name(a) == match_name("Agriculture, Land Use, Natural Resources and Water")
    assert match_name("Committee on Rules") == match_name("Rules")
    assert match_name("Health & Human Services") == match_name("Health and Human Services")


@pytest.mark.parametrize(
    ("title", "role"),
    [
        ("Chairman", "chair"),
        ("co-chair", "chair"),
        ("Chairwoman", "chair"),
        ("presidente", "chair"),
        ("Vice Chair", "vice_chair"),
        ("Vice Chairwoman", "vice_chair"),
        ("first vice chair", "vice_chair"),
        ("Ranking Member", "ranking"),
        ("assistant ranking member", "assistant_ranking"),
        ("Ex Officio", "member"),
        ("alternate", "member"),
        (None, "member"),
    ],
)
def test_seat_roles(title: str | None, role: str) -> None:
    assert seat_role(title) == role


# ----- parsers -------------------------------------------------------------------------------


def test_archive_lists_committee_files_by_state() -> None:
    files = states.committee_files(archive())
    assert sorted(files) == ["ak", "us", "wa"]
    assert len(files["ak"]) == 5


def test_state_committee_parses() -> None:
    files = dict(states.committee_files(archive())["ak"])
    finance = next(v for k, v in files.items() if "lower-Finance" in k)
    c = states.parse_committee(yaml.safe_load(finance), "ak")
    assert (c.org_id, c.name, c.chamber_id, c.classification) == (
        "ocd-organization/ecc5b652-8fae-4277-8bbc-e6078100bc3b",
        "Finance",
        "ak-lower",
        "committee",
    )
    roles = {m.ocd_person_id: m.role for m in c.members}
    assert roles[SCHRAGE] == "chair"  # co-chair
    joint = next(v for k, v in files.items() if "Legislative-Budget" in k)
    j = states.parse_committee(yaml.safe_load(joint), "ak")
    assert (j.chamber_id, j.classification) == (None, "joint")
    assert states.chamber_of("ne", "legislature") == ("ne-legislature", "committee")
    assert states.chamber_of("dc", "legislature") == ("dc-council", "committee")


def test_congress_committees_parse() -> None:
    doc = yaml.safe_load((FIXTURES / "congress" / congress.COMMITTEES).read_bytes())
    snaps = {s.source_key: s for s in congress.parse_committees(doc)}
    assert snaps["govinfo/hsbu00"].name == "Budget Committee"
    assert snaps["govinfo/hsbu00"].chamber_id == "us-lower"
    assert snaps["govinfo/jstx00"].classification == "joint"
    assert snaps["govinfo/jstx00"].chamber_id is None
    sub = snaps["govinfo/ssap02"]
    assert (sub.classification, sub.parent_source_key) == ("subcommittee", "govinfo/ssap00")
    assert congress.membership_key("HSII06") == "govinfo/hsii06"
    assert congress.membership_key("HSII") == "govinfo/hsii00"
    assert congress.committee_name("Joint Economic Committee") == "Joint Economic Committee"


# ----- database ------------------------------------------------------------------------------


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


def _run(conn: Any, store: DirStore, adapter: str, importer: Any, files: list[Any]) -> Run:
    run = Run(conn, adapter, "backfill", commit_every=None)
    raws = [record_raw(conn, store, run.id, adapter, url, body) for url, body in files]
    importer(conn, run, raws)
    run.finish()
    assert run.errors == []
    return run


def seed(conn: Any, store: DirStore) -> None:
    """The people the fixture committees seat, and a session for each jurisdiction."""
    ensure_congress(conn, 119)
    _run(
        conn,
        store,
        "congress-legislators",
        lambda c, r, raws: import_legislators(c, r, raws, today=TODAY),
        [(LEGISLATORS + p.name, p.read_bytes()) for p in sorted((K04 / "legislators").glob("*"))],
    )
    ensure_state(conn, "ak")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '34', '34th Legislature', 'biennium', true,"
        " '2025-01-21', '2026-05-20') on conflict (jurisdiction_id, identifier) do nothing",
        (AK,),
    )
    people = sorted((FIXTURES / "openstates" / "people").glob("*.yml"))
    _run(
        conn,
        store,
        "openstates-people",
        importer_for("ak", today=TODAY),
        [(PEOPLE + p.name, p.read_bytes()) for p in people],
    )


def import_all(conn: Any, store: DirStore) -> tuple[Run, Run]:
    os_run = _run(
        conn,
        store,
        "openstates-people-committees",
        states.importer(today=TODAY),
        [(states.ARCHIVE, archive())],
    )
    us_run = _run(
        conn,
        store,
        "congress-legislators-committees",
        lambda c, r, raws: congress.import_committees(c, r, raws, today=TODAY),
        [
            (LEGISLATORS + n, (FIXTURES / "congress" / n).read_bytes())
            for n in (
                congress.COMMITTEES,
                congress.MEMBERSHIP,
            )
        ],
    )
    return os_run, us_run


def kind_sql() -> str:
    """The People page's committee kind expression, for the person `r.person_id` and the
    session as a parameter."""
    m = re.search(r"const KIND_SQL = `(.*?)`;", VOTE_PAGE.read_text(), re.S)
    assert m, "KIND_SQL moved: update this test"
    sql = m.group(1)
    return sql.replace("$PERSON", "r.person_id").replace("$SESSION", "%s")


def seat_kinds(conn: Any, chamber_id: str) -> dict[str, str]:
    """What the People page seat chart shows for each sitting member of the chamber: the
    session chamberMakeup reads, and KIND_SQL for each person ('none' when null)."""
    cur = conn.cursor()
    cur.execute(
        "select s.id from core.chambers ch join core.sessions s"
        " on s.jurisdiction_id = ch.jurisdiction_id and s.parent_id is null where ch.id = %s"
        " order by s.start_date desc nulls last, s.identifier desc limit 1",
        (chamber_id,),
    )
    session = cur.fetchone()[0]
    cur.execute(
        f"select coalesce(p.ocd_person_id, p.bioguide_id), {kind_sql()}"
        " from core.person_roles r join core.people p on p.id = r.person_id"
        " where r.chamber_id = %s and r.end_date is null",
        (session, chamber_id),
    )
    return {str(k): v or "none" for k, v in cur.fetchall()}


def test_first_import_seats_members_with_kinds(conn: Any, tmp_path: Path) -> None:
    store = DirStore(tmp_path)
    seed(conn, store)
    os_run, us_run = import_all(conn, store)
    assert os_run.counts["states"] == 1  # Alaska; Washington and us are skipped
    assert os_run.counts["committees"] == 5
    assert os_run.counts["seats_added"] > 0
    assert us_run.counts["seats_added"] > 0
    cur = conn.cursor()
    cur.execute(
        "select name, chamber_id, kind, classification from core.committees"
        " where source_key = any(%s) order by name",
        (
            [
                "ocd-organization/ecc5b652-8fae-4277-8bbc-e6078100bc3b",
                "ocd-organization/17b102cc-1657-4a6e-89f2-121736b14de6",
                "ocd-organization/d24ad341-665f-437d-8043-a3971e2836d1",
                "ocd-organization/ab8e7739-6fcc-4621-a2bc-6dac0b753a49",
            ],
        ),
    )
    assert list(cur.fetchall()) == [
        ["Education", "ak-lower", "policy", "committee"],
        ["Finance", "ak-lower", "fiscal", "committee"],
        ["Legislative Budget and Audit", None, "fiscal", "joint"],
        ["Rules", "ak-lower", "rules", "committee"],
    ]
    cur.execute("select k.kind from core.committees k where k.source_key = 'govinfo/ssap02'")
    assert cur.fetchone()[0] == "fiscal"  # an Appropriations subcommittee
    cur.execute(
        "select m.role from core.committee_members m join core.people p on p.id = m.person_id"
        " join core.committees k on k.id = m.committee_id"
        " where p.ocd_person_id = %s and k.name = 'Rules' and k.jurisdiction_id = %s",
        (STUTES, AK),
    )
    assert {r[0] for r in cur.fetchall()} == {"chair"}
    ak_sessions = current_sessions(cur, AK, TODAY)
    us_sessions = current_sessions(cur, US, TODAY)
    assert ak_sessions and us_sessions


def test_people_page_seat_chart_has_committee_kinds(conn: Any, tmp_path: Path) -> None:
    store = DirStore(tmp_path)
    seed(conn, store)
    import_all(conn, store)
    ak = seat_kinds(conn, "ak-lower")
    assert ak[SCHRAGE] == "rules"  # Rules outranks Finance
    assert ak[FOSTER] == "fiscal"
    assert ak[STORY] == "policy"
    us = seat_kinds(conn, "us-lower")
    assert us["J000298"] == "fiscal"  # House Budget
    assert {k for k in us.values()} - {"none"}


def test_second_import_writes_nothing(conn: Any, tmp_path: Path) -> None:
    store = DirStore(tmp_path)
    seed(conn, store)
    import_all(conn, store)

    def state() -> tuple[Any, Any]:
        cur = conn.cursor()
        cur.execute(
            "select id, name, kind, classification, parent_id, last_run_id, active"
            " from core.committees where jurisdiction_id = any(%s) order by id",
            ([AK, US],),
        )
        committees = cur.fetchall()
        cur.execute(
            "select m.id, m.committee_id, m.person_id, m.session_id, m.role"
            " from core.committee_members m join core.committees k on k.id = m.committee_id"
            " where k.jurisdiction_id = any(%s) order by m.id",
            ([AK, US],),
        )
        return committees, cur.fetchall()

    before = state()
    os_run, us_run = import_all(conn, store)
    for run in (os_run, us_run):
        assert run.counts["seats_added"] == 0
        assert run.counts["seats_removed"] == 0
        assert run.counts["kinds_changed"] == 0
    assert state() == before
