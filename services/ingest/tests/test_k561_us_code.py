"""The United States Code from the Law Revision Counsel (K-561, decision 0602): the index and
USLM parsers on recorded fixtures, then the loader against the local database.

The database tests run as kestrel_normalizer inside one transaction that is rolled back. They
replay the recorded download page and Title 1 zip under their real URLs
(fixtures/k561_us_code/README.md): no test calls the source (rule 14). They check the levels and
depth, the section counts, that a re-read of the same release writes nothing, and that a changed
section adds one statutes row while its unchanged neighbours do not.
"""

from __future__ import annotations

import io
import os
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore, RawObject, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.statutes import store, us_code
from kestrel_ingest.statutes.__main__ import US, load_us_code

FIXTURES = Path(__file__).parent / "fixtures" / "k561_us_code"
INDEX = FIXTURES / "download-119-149.html"
ZIP = FIXTURES / "xml_usc01@119-149.zip"
_, TITLES = us_code.parse_index(INDEX.read_bytes(), us_code.ROOT)
TITLE_1 = TITLES[0]
TITLE_42 = next(t for t in TITLES if t.number == "42")


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def title_1_zip(body: bytes | None = None) -> bytes:
    """Title 1's zip, optionally with its XML replaced (a changed section's fixture pair)."""
    if body is None:
        return fixture(ZIP.name)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("usc01.xml", body)
    return out.getvalue()


def changed_title_1() -> bytes:
    with zipfile.ZipFile(io.BytesIO(fixture(ZIP.name))) as archive:
        xml = archive.read("usc01.xml")
    old = b"In determining the meaning of any Act of Congress"
    new = b"In determining the meaning of any Act of Congress, as amended by this section"
    assert old in xml
    return title_1_zip(xml.replace(old, new, 1))


# --- parsers ---------------------------------------------------------------------------------


def test_the_index_names_each_title_and_its_own_release_point() -> None:
    release, titles = us_code.parse_index(fixture(INDEX.name), us_code.ROOT)
    assert release == "119-149"
    by_number = {t.number: t for t in titles}
    assert by_number["1"].currency == "119-149"
    assert by_number["1"].name.startswith("General Provisions")
    assert by_number["1"].url.endswith("/119/149/xml_usc01@119-149.zip")
    assert by_number["42"].cite == "42 U.S.C."


def test_title_1_has_its_nodes_sections_and_depth() -> None:
    nodes, sections = us_code.parse_zip(fixture(ZIP.name), TITLE_1)
    by_cite = {n.cite: n for n in nodes}
    assert by_cite["1 U.S.C."].level == "title"
    assert by_cite["1 U.S.C."].depth == 0 and by_cite["1 U.S.C."].parent_cite is None
    assert by_cite["1 U.S.C. ch. 1"].level == "chapter"
    assert by_cite["1 U.S.C. ch. 1"].depth == 1
    assert by_cite["1 U.S.C. ch. 1"].parent_cite == "1 U.S.C."
    assert by_cite["1 U.S.C. 1"].level == "section"
    assert by_cite["1 U.S.C. 1"].depth == 2
    assert by_cite["1 U.S.C. 1"].official_url == "https://uscode.house.gov/us/usc/t1/s1/"
    assert len(sections) == 39
    assert by_cite["1 U.S.C. 106a"].sort_key > by_cite["1 U.S.C. 106"].sort_key
    assert by_cite["1 U.S.C. 107"].sort_key > by_cite["1 U.S.C. 106a"].sort_key


def test_deeper_levels_get_their_own_depth() -> None:
    xml = (
        b"""<?xml version="1.0" encoding="UTF-8"?>
<uscDoc xmlns="http://xml.house.gov/schemas/uslm/1.0"><main>
<title identifier="/us/usc/t42"><num value="42">Title 42</num><heading>THE PUBLIC HEALTH</heading>
<subtitle identifier="/us/usc/t42/stA"><num value="A">Subtitle A</num><heading>Subtitle</heading>
<division identifier="/us/usc/t42/dA"><num value="A">Division A</num><heading>Division</heading>
<part identifier="/us/usc/t42/pt1"><num value="1">Part 1</num><heading>Part</heading>
<subpart identifier="/us/usc/t42/sptA"><num value="A">Subpart A</num><heading>Subpart</heading>
<chapter identifier="/us/usc/t42/ch1"><num value="1">Chapter 1</num><heading>Chapter</heading>
<subchapter identifier="/us/usc/t42/subchI"><num value="I">Subchapter I</num>"""
        b"""<heading>Subchapter</heading>
<article identifier="/us/usc/t42/art1"><num value="1">Article 1</num><heading>Article</heading>
<subdivision identifier="/us/usc/t42/subdivX"><num value="X">Subdivision X</num>"""
        b"""<heading>Subdivision</heading>
<section identifier="/us/usc/t42/s1983"><num value="1983">&#167; 1983.</num>
<heading>Civil action</heading><content><p>The text.</p></content></section>
</subdivision></article></subchapter></chapter></subpart></part></division></subtitle></title>
</main></uscDoc>"""
    )
    nodes, sections = us_code.parse_zip(title_1_zip(xml), TITLE_42)
    assert [n.depth for n in nodes] == list(range(10))
    assert [n.level for n in nodes] == [
        "title",
        "subtitle",
        "division",
        "part",
        "subpart",
        "chapter",
        "subchapter",
        "article",
        "subdivision",
        "section",
    ]
    assert nodes[-1].cite == "42 U.S.C. 1983"
    assert sections[0].body == "The text."


def test_references_read_both_cite_styles() -> None:
    assert store.references_for(
        store.WA, "See RCW 49.46.010 and chapter 49.46 RCW; also RCW 49.46.020."
    ) == {"RCW 49.46.010", "RCW 49.46", "RCW 49.46.020"}
    assert store.references_for(store.US, "See section 1983 of title 42, and 42 U.S.C. 1984.") == {
        "42 U.S.C. 1983",
        "42 U.S.C. 1984",
    }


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
    """A getter that answers from recorded bytes and stores each payload first (rule 3)."""

    def __init__(self, conn: Any, tmp: Path, files: dict[str, bytes]):
        self.conn = conn
        self.store = DirStore(tmp)
        self.files = files
        self.run: Run | None = None
        self.fetched: list[str] = []

    def __call__(self, url: str) -> RawObject | None:
        assert self.run is not None
        body = self.files.get(url)
        if body is None:
            return None
        self.fetched.append(url)
        return record_raw(self.conn, self.store, self.run.id, us_code.ADAPTER, url, body)


def files(index: bytes | None = None, zip_payload: bytes | None = None) -> dict[str, bytes]:
    index = index if index is not None else fixture(INDEX.name)
    release, titles = us_code.parse_index(index, us_code.ROOT)
    assert release
    return {us_code.ROOT: index, titles[0].url: zip_payload or fixture(ZIP.name)}


def run_us(
    conn: Any, tmp: Path, replay_files: dict[str, bytes] | None = None
) -> tuple[Run, Replay]:
    get = Replay(conn, tmp, replay_files or files())
    run = get.run = Run(conn, us_code.ADAPTER, "live", US, commit_every=None)
    load_us_code(conn, run, get, titles={"1"})
    run.finish()
    assert run.errors == []
    return run, get


def rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    return [tuple(r) for r in cur.fetchall()]


def nodes(conn: Any) -> list[tuple[Any, ...]]:
    return rows(
        conn,
        "select cite, level, parent_cite, depth, section_count, heading, source_stamp"
        " from core.statute_nodes where jurisdiction_id = %s order by depth, sort_key",
        US,
    )


def statutes(conn: Any) -> list[tuple[Any, ...]]:
    return rows(
        conn,
        "select cite, as_of, title, body, history, notes from core.statutes"
        " where jurisdiction_id = %s order by cite, as_of",
        US,
    )


def references(conn: Any) -> list[tuple[str, str]]:
    return rows(
        conn,
        "select from_cite, to_cite from core.statute_references"
        " where jurisdiction_id = %s order by 1, 2",
        US,
    )


def test_title_1_loads_its_tree_sections_and_counts(conn: Any, tmp_path: Path) -> None:
    run, _ = run_us(conn, tmp_path)
    tree = {r[0]: r for r in nodes(conn)}
    assert tree["1 U.S.C."][1:7] == (
        "title",
        None,
        0,
        39,
        "GENERAL PROVISIONS",
        "119-149",
    )
    assert tree["1 U.S.C. ch. 1"][1:5] == ("chapter", "1 U.S.C.", 1, 8)
    assert tree["1 U.S.C. 1"][1:5] == ("section", "1 U.S.C. ch. 1", 2, 0)
    assert tree["1 U.S.C. 1"][4] == 0  # a section has no sections beneath it
    got = statutes(conn)
    assert len(got) == 39
    first = next(r for r in got if r[0] == "1 U.S.C. 1")
    assert first[2] == "Words denoting number, gender, and so forth"
    assert first[3].startswith("In determining the meaning of any Act of Congress")
    assert first[4] is not None and "61 Stat. 633" in first[4]
    assert first[5] is not None and "Editorial Notes" in first[5]
    assert run.counts["titles_read"] == 1
    assert run.counts["nodes_added"] == 43
    assert run.counts["statutes_added"] == 39


def test_the_same_release_twice_writes_nothing(conn: Any, tmp_path: Path) -> None:
    run_us(conn, tmp_path)
    before = (statutes(conn), nodes(conn), references(conn))
    run, get = run_us(conn, tmp_path)
    assert (statutes(conn), nodes(conn), references(conn)) == before
    assert get.fetched == [us_code.ROOT]  # the page only: the title's release did not change
    assert run.counts["titles_unchanged"] == 1
    assert run.counts["statutes_added"] == 0 and run.counts["nodes_changed"] == 0


def test_a_changed_section_gets_a_new_row_and_only_it(conn: Any, tmp_path: Path) -> None:
    run_us(conn, tmp_path)
    conn.cursor().execute(
        "update core.statutes set as_of = as_of - 7 where jurisdiction_id = %s", (US,)
    )
    first = statutes(conn)
    old_page = fixture(INDEX.name)
    new_page = old_page.replace(b"119-149", b"119-150")
    run, get = run_us(conn, tmp_path, files(new_page, changed_title_1()))
    assert any("xml_usc01@119-150.zip" in url for url in get.fetched)
    after = statutes(conn)
    assert len(after) == 40
    s1 = [r for r in after if r[0] == "1 U.S.C. 1"]
    assert len(s1) == 2 and s1[0] == next(r for r in first if r[0] == "1 U.S.C. 1")
    assert s1[1][1] > s1[0][1]
    assert "as amended by this section" in s1[1][3]
    assert run.counts["statutes_changed"] == 1
    assert run.counts["statutes_unchanged"] == 38


def test_references_are_stored_from_stored_text(conn: Any, tmp_path: Path) -> None:
    run, _ = run_us(conn, tmp_path)
    section = store.Section(
        cite="42 U.S.C. 1983",
        title="Civil action for deprivation of rights",
        body="See section 1984 of title 42 and 42 U.S.C. 1985.",
        history=None,
        notes=None,
    )
    store.record_statute(conn, US, section, "https://uscode.house.gov/", None, run.id)
    first = store.refresh_references(conn, US)
    assert first["references_added"] == 2
    stored = references(conn)
    assert ("42 U.S.C. 1983", "42 U.S.C. 1984") in stored
    assert ("42 U.S.C. 1983", "42 U.S.C. 1985") in stored
    # A rebuild with no change writes nothing.
    assert store.refresh_references(conn, US) == {
        "references_added": 0,
        "references_deleted": 0,
    }
