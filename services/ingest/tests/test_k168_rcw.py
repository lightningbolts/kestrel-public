"""The RCW from the Code Reviser (K-168, decision 0599): the parser on recorded fixtures, then the
loader and the links against the local database.

The database tests run as kestrel_normalizer inside one transaction that is rolled back, and
replay the recorded files under their real URLs (fixtures/k168_rcw/manifest.json): no test calls
the source (rule 14). They check that Title 49's tree and sections load, that the same files read
twice write nothing (rule 4), that a changed section, and only it, gets a new row with a new
as_of, and that bill sections link to the statutes they change.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, RawObject, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.statutes import store, wa_rcw
from kestrel_ingest.statutes.__main__ import WA, load_rcw

FIXTURES = Path(__file__).parent / "fixtures" / "k168_rcw"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


# --- parsers ---------------------------------------------------------------------------------


def test_listing_names_folders_and_files_with_their_stamps() -> None:
    root = wa_rcw.parse_listing(fixture("root.html"), MANIFEST["root.html"])
    titles = [wa_rcw.node_for(e.name) for e in root]
    cites = [n.cite for n in titles if n is not None]
    assert "RCW 49" in cites and "RCW 9A" in cites and "RCW 82A" in cites
    assert all(n is None or n.level == "title" for n in titles)
    assert wa_rcw.node_for("Images") is None

    chapter = wa_rcw.parse_listing(fixture("ch4946.html"), MANIFEST["ch4946.html"])
    by_cite = {wa_rcw.node_for(e.name).cite: e for e in chapter}  # type: ignore[union-attr]
    s020 = by_cite["RCW 49.46.020"]
    assert s020.url == MANIFEST["s4946020.htm"]
    assert s020.stamp == "7/12/2024 2:09 PM 7900"
    assert not s020.is_dir
    assert by_cite["RCW 49.46"].url == MANIFEST["ch4946.htm"]


def test_nodes_have_parents_and_sort_in_code_order() -> None:
    title = wa_rcw.node_for("RCW 9A TITLE")
    chapter = wa_rcw.node_for("RCW 49 . 46 CHAPTER")
    section = wa_rcw.node_for("RCW 49 . 46 .020")
    assert title == wa_rcw.Node("title", "RCW 9A", None, "0009A")
    assert chapter == wa_rcw.Node("chapter", "RCW 49.46", "RCW 49", "0049.46")
    assert section is not None and section.parent_cite == "RCW 49.46"
    assert section.official_url == "https://app.leg.wa.gov/RCW/default.aspx?cite=49.46.020"
    keys = [
        wa_rcw.node_for(f"RCW 82 . 04 .{s}").sort_key  # type: ignore[union-attr]
        for s in ("260", "2602", "261", "29")
    ]
    assert keys == sorted(keys)
    assert (
        wa_rcw.node_for("RCW 9 TITLE").sort_key
        < title.sort_key
        < wa_rcw.node_for(  # type: ignore[union-attr]
            "RCW 10 TITLE"
        ).sort_key
    )


def test_title_and_chapter_headings() -> None:
    assert wa_rcw.parse_heading(fixture("title49.htm")) == "LABOR REGULATIONS"
    chapter = wa_rcw.parse_heading(fixture("ch4946.htm"))
    assert chapter == "MINIMUM WAGE REQUIREMENTS AND LABOR STANDARDS"


def test_section_text_history_and_notes() -> None:
    s = wa_rcw.parse_section(fixture("s4946020.htm"), "RCW 49.46.020")
    assert s.title == "Minimum hourly wage—Paid sick leave."
    lines = s.body.split("\n")
    assert lines[0].startswith("(1)(a) Beginning January 1, 2017, and until January 1, 2018,")
    assert "<" not in s.body and "PDF" not in s.body
    assert s.history is not None and s.history.startswith("2019 c 236 s 2; 2017 c 2 s 3")
    assert s.notes is not None and s.notes.startswith("Findings—2019 c 236:")
    assert "NOTES:" not in s.notes


def test_a_section_with_dated_versions_keeps_each() -> None:
    s = wa_rcw.parse_section(fixture("s8204260.htm"), "RCW 82.04.260")
    versions = s.body.split("\n\n")
    assert len(versions) == 3
    assert versions[0].split("\n")[0].endswith("(Effective until January 1, 2027.)")
    second = versions[1].split("\n")[0]
    assert second.endswith("(Effective January 1, 2027, until January 1, 2034.)")
    assert versions[2].split("\n")[0].endswith("(Effective January 1, 2034.)")
    assert s.title.startswith("Tax on manufacturers and processors of various foods")
    assert "Effective" not in s.title


def test_hash_ignores_markup_and_sees_the_law() -> None:
    before = wa_rcw.parse_section(fixture("s4946010.htm"), "RCW 49.46.010")
    rewrapped = wa_rcw.parse_section(fixture("s4946010-after.htm"), "RCW 49.46.010")
    assert store.content_hash(before) == store.content_hash(rewrapped)
    a = wa_rcw.parse_section(fixture("s4946020.htm"), "RCW 49.46.020")
    b = wa_rcw.parse_section(fixture("s4946020-after.htm"), "RCW 49.46.020")
    assert store.content_hash(a) != store.content_hash(b)


# --- the database ------------------------------------------------------------------------------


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


class Replay:
    """A getter that answers from the recorded files, storing each payload first (rule 3). A URL
    with no recorded file (the other chapters of Title 49) answers None, as a failed fetch does."""

    def __init__(self, conn: Any, tmp: Path, override: dict[str, str] | None = None):
        self.conn = conn
        self.store = DirStore(tmp)
        self.files = {url: name for name, url in MANIFEST.items()}
        for name, after in (override or {}).items():
            self.files[MANIFEST[name]] = after
        self.run: Run | None = None
        self.fetched: list[str] = []

    def __call__(self, url: str) -> RawObject | None:
        assert self.run is not None
        name = self.files.get(url)
        if name is None:
            return None
        self.fetched.append(name)
        return record_raw(self.conn, self.store, self.run.id, wa_rcw.ADAPTER, url, fixture(name))


def run_rcw(conn: Any, tmp: Path, override: dict[str, str] | None = None) -> tuple[Run, Replay]:
    get = Replay(conn, tmp, override)
    run = get.run = Run(conn, wa_rcw.ADAPTER, "live", WA, commit_every=None)
    load_rcw(conn, run, get, titles={"49"})
    run.finish()
    assert run.errors == []
    return run, get


def rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    return [tuple(r) for r in cur.fetchall()]


def statutes(conn: Any) -> list[tuple[Any, ...]]:
    return rows(
        conn,
        "select cite, as_of, sha256, title, body from core.statutes where jurisdiction_id = %s"
        " order by cite, as_of",
        WA,
    )


def nodes(conn: Any) -> list[tuple[Any, ...]]:
    return rows(
        conn,
        "select cite, level, parent_cite, sort_key, heading, source_stamp, changed_at"
        " from core.statute_nodes where jurisdiction_id = %s order by sort_key",
        WA,
    )


def test_title_49_loads_its_tree_and_sections(conn: Any, tmp_path: Path) -> None:
    run, get = run_rcw(conn, tmp_path)
    tree = {r[0]: r for r in nodes(conn)}
    assert tree["RCW 49"][1:5] == ("title", None, "0049", "LABOR REGULATIONS")
    assert tree["RCW 49.46"][1:5] == (
        "chapter",
        "RCW 49",
        "0049.46",
        "MINIMUM WAGE REQUIREMENTS AND LABOR STANDARDS",
    )
    assert tree["RCW 49.46.020"][1:5] == (
        "section",
        "RCW 49.46",
        "0049.46.020",
        "Minimum hourly wage—Paid sick leave.",
    )
    got = statutes(conn)
    assert [r[0] for r in got] == ["RCW 49.46.010", "RCW 49.46.020"]
    official = rows(
        conn,
        "select official_url from core.statute_nodes where cite = 'RCW 49.46.020'",
    )
    assert official == [("https://app.leg.wa.gov/RCW/default.aspx?cite=49.46.020",)]
    assert run.counts["statutes_added"] == 2
    # A walk of one title is not complete, so it marks nothing removed.
    assert "nodes_removed" not in run.counts


def test_the_same_files_twice_write_nothing(conn: Any, tmp_path: Path) -> None:
    run_rcw(conn, tmp_path)
    before = (statutes(conn), nodes(conn))
    run, get = run_rcw(conn, tmp_path)
    assert (statutes(conn), nodes(conn)) == before
    # Unchanged stamps: only the listings are read again, no file.
    assert not any(name.endswith(".htm") for name in get.fetched)
    assert run.counts["statutes_added"] == 0 and run.counts["nodes_changed"] == 0
    # The same files fetched again (a forced read) still write nothing.
    get2 = Replay(conn, tmp_path)
    run2 = get2.run = Run(conn, wa_rcw.ADAPTER, "live", WA, commit_every=None)
    load_rcw(conn, run2, get2, titles={"49"}, force=True)
    assert "s4946020.htm" in get2.fetched
    assert statutes(conn) == before[0]
    assert run2.counts["statutes_unchanged"] == 2


def test_a_changed_section_gets_a_new_row_and_only_it(conn: Any, tmp_path: Path) -> None:
    run_rcw(conn, tmp_path)
    # The first read was a week ago.
    conn.cursor().execute(
        "update core.statutes set as_of = as_of - 7 where jurisdiction_id = %s", (WA,)
    )
    first = statutes(conn)
    run, get = run_rcw(
        conn,
        tmp_path,
        {
            "ch4946.html": "ch4946-after.html",
            "s4946020.htm": "s4946020-after.htm",
            "s4946010.htm": "s4946010-after.htm",
        },
    )
    # Both files had new stamps, so both were read; only 49.46.020's law changed.
    assert {"s4946010-after.htm", "s4946020-after.htm"} <= set(get.fetched)
    after = statutes(conn)
    assert len(after) == 3
    s010 = [r for r in after if r[0] == "RCW 49.46.010"]
    assert s010 == [r for r in first if r[0] == "RCW 49.46.010"]
    s020 = [r for r in after if r[0] == "RCW 49.46.020"]
    assert len(s020) == 2 and s020[0] == [r for r in first if r[0] == "RCW 49.46.020"][0]
    assert s020[1][1] > s020[0][1]
    assert "eleven dollars and ten cents per hour" in s020[1][4]
    assert run.counts["statutes_added"] == 0 and run.counts["statutes_changed"] == 1
    assert run.counts["statutes_unchanged"] == 1


def _bill(conn: Any, session: str, number: int) -> tuple[str, str]:
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'biennium', true, '2025-01-13', '2026-12-31')"
        " on conflict do nothing",
        (WA, session, session + " Regular Session"),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = %s",
        (WA, session),
    )
    session_id = cur.fetchone()[0]
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier,"
        " title, stage, content_hash, changed_at) values (%s, %s, 'HB', %s, %s, 'Minimum wage',"
        " 'introduced', '\\x00', now()) returning id",
        (WA, session_id, number, f"HB {number}"),
    )
    bill = cur.fetchone()[0]
    cur.execute(
        "insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)"
        " values (%s, 'v1', 'Original', 1, 'https://lawfilesext.leg.wa.gov/x') returning id",
        (bill,),
    )
    return str(bill), str(cur.fetchone()[0])


SECTIONS = [
    (
        1,
        "Sec. 1.",
        "RCW 49.46.020",
        "amend",
        "Sec. 1. RCW 49.46.020 and 2019 c 236 s 2 are each amended to read as follows:\n(1) ...",
    ),
    (
        2,
        "NEW SECTION. Sec. 2.",
        None,
        "new",
        "NEW SECTION. Sec. 2. A new section is added to chapter 49.46 RCW to read as follows:\n...",
    ),
    (
        3,
        "NEW SECTION. Sec. 3.",
        None,
        "repeal",
        "NEW SECTION. Sec. 3. The following acts or parts of acts are each repealed:\n"
        "(1) RCW 49.46.005 (Declaration) and 1989 c 1 s 1; and\n"
        "(2) RCW 49.46.040 (Duties) and 1959 c 294 s 4.",
    ),
    (
        4,
        "NEW SECTION. Sec. 4.",
        None,
        "recodify",
        "NEW SECTION. Sec. 4. RCW 49.46.065 is recodified as a section in chapter 49.48 RCW.",
    ),
    (
        5,
        "Sec. 5.",
        "RCW 49.99.999",
        "amend",
        "Sec. 5. RCW 49.99.999 and 2020 c 1 s 1 are each amended to read as follows:\n...",
    ),
]


def test_bill_sections_link_to_the_statutes_they_change(conn: Any, tmp_path: Path) -> None:
    run_rcw(conn, tmp_path)
    bill, version = _bill(conn, "2025-2026", 9168)
    cur = conn.cursor()
    for ordinal, heading, cite, kind, body in SECTIONS:
        cur.execute(
            "insert into core.bill_version_sections (version_id, ordinal, heading, amends_cite,"
            " change_kind, body, char_start, char_end) values (%s, %s, %s, %s, %s, %s, 0, %s)",
            (version, ordinal, heading, cite, kind, body, len(body)),
        )
    first = store.refresh_links(conn, WA)
    links = rows(
        conn,
        "select cite, kind from core.statute_bill_links where bill_id = %s order by cite, kind",
        bill,
    )
    assert links == [
        ("RCW 49.46", "adds"),
        ("RCW 49.46.005", "repeals"),
        ("RCW 49.46.020", "amends"),
        ("RCW 49.46.040", "repeals"),
        ("RCW 49.46.065", "recodifies"),
        ("RCW 49.99.999", "amends"),
    ]
    assert first["links_added"] >= 6
    # Rebuilding with no change writes nothing.
    assert store.refresh_links(conn, WA) == {"links_added": 0, "links_deleted": 0}
    # A section that no longer amends drops its link.
    cur.execute(
        "update core.bill_version_sections set amends_cite = null, change_kind = 'none'"
        " where version_id = %s and ordinal = 5",
        (version,),
    )
    assert store.refresh_links(conn, WA) == {"links_added": 0, "links_deleted": 1}
    # The acceptance check: an amended cite with no stored statute is listed.
    cur.execute(
        "update core.bill_version_sections set amends_cite = 'RCW 49.99.999', change_kind = 'amend'"
        " where version_id = %s and ordinal = 5",
        (version,),
    )
    assert store.unresolved(conn, WA, "2025-2026") == ["RCW 49.99.999"]
    assert "RCW 49.46.020" not in store.unresolved(conn, WA)


def test_statutes_write_no_events(conn: Any, tmp_path: Path) -> None:
    before = rows(conn, "select count(*) from core.bill_events")
    run_rcw(conn, tmp_path)
    assert rows(conn, "select count(*) from core.bill_events") == before


def test_nodes_have_depth_and_section_counts(conn: Any, tmp_path: Path) -> None:
    run_rcw(conn, tmp_path)
    tree = {
        r[0]: r
        for r in rows(
            conn,
            "select cite, depth, section_count from core.statute_nodes where jurisdiction_id = %s",
            WA,
        )
    }
    assert tree["RCW 49"] == ("RCW 49", 0, 2)
    assert tree["RCW 49.46"] == ("RCW 49.46", 1, 2)
    assert tree["RCW 49.46.020"] == ("RCW 49.46.020", 2, 0)


def test_stored_sections_give_up_their_cross_references(conn: Any, tmp_path: Path) -> None:
    run_rcw(conn, tmp_path)
    refs = {
        tuple(r)
        for r in rows(
            conn,
            "select from_cite, to_cite from core.statute_references where jurisdiction_id = %s",
            WA,
        )
    }
    assert ("RCW 49.46.020", "RCW 49.46.200") in refs
    assert ("RCW 49.46.010", "RCW 49.96.010") in refs
    assert store.refresh_references(conn, WA) == {
        "references_added": 0,
        "references_deleted": 0,
    }


def _amend(conn: Any, version: str, ordinal: int, cite: str) -> None:
    body = f"Sec. {ordinal}. RCW {cite.removeprefix('RCW ')} is amended to read as follows:\n..."
    conn.cursor().execute(
        "insert into core.bill_version_sections (version_id, ordinal, heading, amends_cite,"
        " change_kind, body, char_start, char_end) values (%s, %s, %s, %s, 'amend', %s, 0, %s)",
        (version, ordinal, f"Sec. {ordinal}.", cite, body, len(body)),
    )


def test_activity_counts_a_bill_once_per_node_and_rolls_up(conn: Any, tmp_path: Path) -> None:
    run_rcw(conn, tmp_path)
    first_bill, first_version = _bill(conn, "2025-2026", 9169)
    second_bill, second_version = _bill(conn, "2025-2026", 9170)
    _amend(conn, first_version, 1, "RCW 49.46.020")
    _amend(conn, first_version, 2, "RCW 49.46.020")
    _amend(conn, second_version, 1, "RCW 49.46.010")
    conn.cursor().execute(
        "update core.bills set last_action_on = '2026-04-01' where id in (%s, %s)",
        (first_bill, second_bill),
    )
    store.refresh_links(conn, WA)
    counts = store.refresh_activity(conn, WA)
    assert counts["activity_added"] >= 4
    got = {
        r[0]: (r[1], r[2], str(r[3]))
        for r in rows(
            conn,
            "select a.cite, a.bills, a.sections, a.last_action_on"
            "  from core.statute_activity a"
            "  join core.sessions s on s.id = a.session_id"
            " where a.jurisdiction_id = %s and s.identifier = '2025-2026'",
            WA,
        )
    }
    # Two sections of one bill change 49.46.020: one bill, both sections. Both bills reach the
    # chapter and the title, each counted once there.
    assert got["RCW 49.46.020"] == (1, 2, "2026-04-01")
    assert got["RCW 49.46.010"] == (1, 1, "2026-04-01")
    assert got["RCW 49.46"] == (2, 3, "2026-04-01")
    assert got["RCW 49"] == (2, 3, "2026-04-01")
    assert store.refresh_activity(conn, WA) == {
        "activity_added": 0,
        "activity_changed": 0,
        "activity_deleted": 0,
        "code_bills_added": 0,
        "code_bills_deleted": 0,
    }
